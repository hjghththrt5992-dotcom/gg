import asyncio, base64, hmac, os, sqlite3, time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web
from playwright.async_api import async_playwright

HOST = "fuckdarioamodei.com"


class Engine:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS stats(id INTEGER PRIMARY KEY, total INTEGER, rate INTEGER)")
        self.total, self.rate = self.db.execute("SELECT total,rate FROM stats WHERE id=1").fetchone() or (0,1)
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

    async def drive(self, page, blocked):
        button=page.get_by_role('button',name='Fuck Dario',exact=True)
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
            await button.click(timeout=3000)
            self.total+=1
            self.clicks.append(time.time())
            self.message='运行中'
            if start-saved>=1:
                self.save()
                saved=start
            await asyncio.sleep(max(.001,1/self.rate-(time.monotonic()-start)))

    async def run(self):
        try:
            async with async_playwright() as p:
                browser=await p.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
                try:
                    page=await browser.new_page()
                    blocked=asyncio.Event()
                    def check(r):
                        if urlsplit(r.url).hostname==HOST and r.status>=400 and r.request.resource_type in ('document','xhr','fetch'):
                            blocked.set()
                    page.on('response',check)
                    await page.goto('https://'+HOST+'/',wait_until='domcontentloaded',timeout=25000)
                    if blocked.is_set():
                        self.message='网站拒绝请求，已停止'
                        return
                    await page.get_by_role('button',name='Fuck Dario',exact=True).wait_for(timeout=12000)
                    await self.drive(page,blocked)
                finally:
                    await browser.close()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.message='执行失败，已停止 · '+type(exc).__name__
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
    app.on_cleanup.append(close)
    return app


if __name__=='__main__':
    web.run_app(make_app(Engine(os.getenv('DB_PATH','stats.db')),os.environ['ADMIN_PASSWORD']),
                port=int(os.getenv('PORT','8080')),host=os.getenv('BIND','127.0.0.1'))
