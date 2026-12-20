import re, asyncio, base64, hmac, os, sqlite3, time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web
from playwright.async_api import async_playwright, TimeoutError as BrowserTimeout

HOST = "fuckdarioamodei.com"


class Engine:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS stats(id INTEGER PRIMARY KEY, total INTEGER, rate INTEGER)")
        self.total, self.rate = self.db.execute("SELECT total,rate FROM stats WHERE id=1").fetchone() or (0,10)
        self.clicks = deque(maxlen=4000)
        self.job = None
        self.message = "已暂停"
        self.lock = asyncio.Lock()

    def save(self):
        with self.db:
            self.db.execute("REPLACE INTO stats VALUES(1,?,?)",(self.total,self.rate))

    def status(self):
        now = time.time()
        bars = [0]*60
        live = 0
        for t in reversed(self.clicks):
            age = int(now)-int(t)
            if age>60:
                break
            if age>=1:
                bars[-age]+=1
            live += t>now-1
        return dict(active=bool(self.job and not self.job.done()),state=self.message,
                    total=self.total,rate=self.rate,live=live,history=bars)

    async def control(self, action, rate=None):
        async with self.lock:
            if action=='pause':
                if self.job and not self.job.done():
                    self.job.cancel()
                    await asyncio.gather(self.job,return_exceptions=True)
                self.message='已暂停'
            else:
                if action not in ('start','rate') or type(rate)!=int or not 1<=rate<=50:
                    raise web.HTTPBadRequest()
                self.rate=rate
                if action=='start' and (not self.job or self.job.done()):
                    self.message='正在打开目标网页'
                    self.job=asyncio.create_task(self.run())
            self.save()
            return self.status()

    def button(self,page):
        return page.get_by_role('button',name=re.compile(r'^\s*Fuck\s+Dario\s*$',re.I))

    async def drive(self, page, blocked):
        button=self.button(page)
        saved=time.monotonic()
        while True:
            if blocked.is_set():
                self.message='网站拒绝或限制请求，已停止'
                return
            url=urlsplit(page.url)
            if url.scheme!='https' or url.hostname!=HOST:
                self.message='目标网址已改变，已停止'
                return
            start=time.monotonic()
            if not await button.count() or not await button.is_visible() or not await button.is_enabled():
                self.message='按钮不可用，已停止'
                return
            if blocked.is_set():
                continue
            self.stage='点击按钮'
            await button.click(timeout=6000)
            self.total+=1
            self.clicks.append(time.time())
            self.message='运行中'
            if start-saved>=1:
                self.save()
                saved=start
            await asyncio.sleep(max(.001,1/self.rate-(time.monotonic()-start)))

    async def run(self,probe=False):
        self.stage='启动 Chromium'
        def display(text):
            print('scope:',text,flush=True)
            if not probe:
                self.message=text
        try:
            async with async_playwright() as p:
                browser=await p.chromium.launch(headless=True,args=['--disable-dev-shm-usage'],timeout=45000)
                try:
                    self.stage='新建页面'
                    page=await browser.new_page(viewport={'width':1440,'height':1080},reduced_motion='reduce')
                    blocked=asyncio.Event()
                    def check(r):
                        if urlsplit(r.url).hostname==HOST and r.status>=400 and r.request.resource_type in ('document','xhr','fetch'):
                            print('scope: HTTP',r.status,r.request.resource_type,flush=True)
                            blocked.set()
                    page.on('response',check)
                    self.stage='加载目标网页'
                    display(self.stage)
                    response=await page.goto('https://'+HOST+'/',wait_until='commit',timeout=45000)
                    if not response or not response.ok or blocked.is_set():
                        display('网页响应异常，已停止 · HTTP '+str(response.status if response else '未知'))
                        return
                    if urlsplit(page.url).hostname!=HOST:
                        display('目标网址发生变化，已停止')
                        return
                    self.stage='等待目标按钮'
                    display(self.stage)
                    button=self.button(page)
                    try:
                        await button.wait_for(state='visible',timeout=25000)
                        self.stage='检查按钮是否可操作'
                        def summary():
                            return button.evaluate("""el => {
                              const r=el.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
                              const hit=document.elementFromPoint(x,y);
                              return {x,y,disabled:el.disabled,enabled:el.getAttribute('aria-disabled'),
                                      center:el.contains(hit),top:hit?.tagName}
                            }""",timeout=2000)
                        print("scope: button",await summary(),flush=True)
                        await button.click(trial=True,timeout=10000)
                    except BrowserTimeout:
                        if not page.is_closed():
                            title=(await page.title())[:80]
                            labels=await page.locator('button').all_inner_texts()
                            print('scope: title',repr(title),'buttons',repr(labels)[:150],flush=True)
                        raise
                    if blocked.is_set():
                        display('网页请求失败，已停止')
                        return
                    display('按钮检查通过')
                    if not probe:
                        await self.drive(page,blocked)
                finally:
                    await browser.close()
        except asyncio.CancelledError:
            raise
        except BrowserTimeout as exc:
            print('scope:',str(exc)[-900:],flush=True)
            display(self.stage+'超时，已停止')
        except Exception as exc:
            print('scope:',str(exc)[:300],flush=True)
            display(self.stage+'失败，已停止 · '+type(exc).__name__)
        finally:
            self.save()


def make_app(engine,password):
    if len(password)<16:
        raise ValueError('请配置至少 16 位的控制台密码')
    auth=b'Basic '+base64.b64encode(('admin:'+password).encode())
    async def handle(req):
        if not hmac.compare_digest(req.headers.get('Authorization','').encode(),auth):
            raise web.HTTPUnauthorized(headers={'WWW-Authenticate':'Basic realm="Clickscope", charset="UTF-8"'})
        headers={'Cache-Control':'no-store','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'}
        if req.path=='/':
            return web.Response(text=Path(__file__).with_name('index.html').read_text(),content_type='text/html',headers=headers)
        if req.method=='POST':
            if req.headers.get('X-Scope')!='control' or req.content_type!='application/json':
                raise web.HTTPForbidden()
            data=await req.json()
            result=await engine.control(data.get('action'),data.get('rate'))
        else:
            result=engine.status()
        return web.json_response(result,headers=headers)
    async def close(app):
        await engine.control('pause')
        engine.db.close()
    app=web.Application(client_max_size=2048)
    async def health(req):
        return web.Response(text='ok')
    app.router.add_get('/healthz',health)
    app.router.add_get('/',handle)
    app.router.add_get('/api',handle)
    app.router.add_post('/api',handle)
    async def startup(app):
        engine.job=asyncio.create_task(engine.run(probe=True))
        engine.message='自检中（不会点击）'
        def done(job):
            if engine.job is job:
                engine.message='已暂停'
        engine.job.add_done_callback(done)
    if os.getenv('RENDER')=='true':
        app.on_startup.append(startup)
    app.on_cleanup.append(close)
    return app


if __name__=='__main__':
    web.run_app(make_app(Engine(os.getenv('DB_PATH','stats.db')),os.environ['ADMIN_PASSWORD']),
                port=int(os.getenv('PORT','8080')),host=os.getenv('BIND','127.0.0.1'))
