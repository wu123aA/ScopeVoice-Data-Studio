"""V0.5 admin UI regression. Run from project root after building dist-admin.
Uses its own temporary SQLite database, audio root, browser profile and port.
"""
import json, os, secrets, sqlite3, sys, socket, tempfile, threading, time
from pathlib import Path
from openpyxl import Workbook
from playwright.sync_api import sync_playwright, expect
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'artifacts' / 'admin-trust'
BUILD = ROOT / 'frontend' / os.getenv('STUDIO_SMOKE_DIST','dist-v051')

def seed(tmp):
    book = Workbook(write_only=True)
    rows = book.create_sheet()
    rows.append(('朗读文本', 'ASR 标签', '语言', '分类', '外部编号', '术语', '指定读法', '备选文本'))
    rows.append(('将 Trigger Level 设置为 500 mV', '将 Trigger Level 设置为五百毫伏', '混合', '电平', 'Acquire_2', 'Trigger', '五百毫伏', '混合标注'))
    rows.append(('关闭触发', None, '中文', '电平', 'Acquire_2', 'Trigger', '', '关闭'))
    for i in range(2, 9660):
        rows.append((f'采集指令 {i+1}', None, '中文', '通道', 'i'+str(i), 'FFT' if i<42 else 'AC', '', '其他'))
    book.save(tmp / 'batch.xlsx')
    single = Workbook()
    single.active.append(['测试独立指令'])
    single.active.append(['测试指令二'])
    single.save(tmp / 'noheader.xlsx')

def exercise(base, tmp):
    result = {'source':'Headless Chrome, simulated LAN status and clipboard, actual QR encode and decode', 'screen_widths':{}}
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel='chrome', headless=True, args=['--disable-background-networking'])
        result['chrome'] = b.version
        ctx = b.new_context(viewport=dict(width=1440,height=900), locale='zh-CN', permissions=['clipboard-read','clipboard-write'])
        page = ctx.new_page()
        page.add_init_script("Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>window.clip=t,readText:async()=>window.clip}})")
        page.set_default_timeout(18000)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        def button(text):
            return page.get_by_role('button', name=text, exact=True)
        def label(text):
            return page.get_by_label(text, exact=True)
        def counts():
            with sqlite3.connect((tmp/'studio.sqlite3').as_uri()+'?mode=ro',uri=True) as con:
                return {t:con.execute('SELECT count(*) FROM '+t).fetchone()[0] for t in ('participants','assignments','campaigns')}
        def shot(name):
            page.wait_for_timeout(120)
            result['screen_widths'][name] = page.evaluate('[innerWidth,document.documentElement.scrollWidth]')
            assert len(set(result['screen_widths'][name]))==1
            page.screenshot(path=OUT/(name+'.png'), mask=[
                page.locator('.account'),page.locator('#sv-url'),page.locator('dialog img'),page.locator('dialog .mono')
            ],mask_color='#8ba0ac')
        def upload(name, path, n):
            button('新建语料库').click()
            label('语料库名称').fill(name)
            button('创建并进入').click()
            button('导入语料').click()
            page.locator('input[type=file]').set_input_files(tmp/path)
            page.get_by_text('导入预览 · '+str(n)+' 条可导入').wait_for(timeout=35000)
            if path=='batch.xlsx':
                label('映射自定义标签').select_option(index=8)
            else:
                expect(page.get_by_role('checkbox',name='首行是表头')).not_to_be_checked()
            button('确认导入').click()
            button('创建采集任务').wait_for(timeout=35000)
        def preview():
            with page.expect_response(lambda r:r.url.endswith('/api/campaigns/preview')) as res:
                button('预览任务').click()
            assert res.value.ok,res.value.status
            button('发布任务').wait_for()
            return res.value.json()
        def publish():
            with page.expect_response(lambda r:r.url.endswith('/api/campaigns') and r.request.method=='POST') as res:
                button('发布任务').click()
            assert res.value.ok,res.value.status
            button('复制链接').wait_for()
            return res.value.json()
        page.goto(base+'/admin')
        name=secrets.token_hex(6)
        pw_value=secrets.token_urlsafe(24)
        for k,v in [('用户名',name),('密码',pw_value),('确认密码',pw_value)]:
            label(k).fill(v)
        button('创建管理员账号').click()
        page.get_by_text('管理语料库',exact=True).click()
        upload('多列语料', 'batch.xlsx', 9660)
        assert counts()==dict(participants=0,assignments=0,campaigns=0)
        start=time.perf_counter()
        button('创建采集任务').click()
        label('任务名称').fill('顺序采集验证')
        label('每人录音数量').fill('20')
        label('目标参与人数').fill('5')
        first=preview()
        assert [first[k] for k in ('candidates','distinct','positions','min_people')]==[9660,20,100,5]
        assert first['distribution']=={'0':9640,'5':20}
        assert counts()==dict(participants=0,assignments=0,campaigns=0)
        result['A02']={k:first[k] for k in ('candidates','distinct','positions','distribution')}
        result['after_preview']=counts()
        expect(page.locator('dialog')).to_contain_text('计划覆盖 20 条不同指令，每条 5 人，共 100 个录音位置')
        shot('sequence-preview')
        c=publish()
        button('复制链接').click()
        button('已复制').wait_for()
        result['seconds_ready_to_copy']=round(time.perf_counter()-start,3)
        assert page.evaluate('navigator.clipboard.readText()')=='https://192.168.12.3:8443'+c['link']
        assert result['seconds_ready_to_copy'] < 60
        assert counts()==dict(participants=0,assignments=0,campaigns=1)
        button('关闭').click()
        button('详情').click()
        page.get_by_text('将 Trigger Level 设置为五百毫伏',exact=True).first.wait_for()
        shot('sequence-detail')
        button('关闭').click()
        button('复制任务').click()
        button('确认复制并发布').click()
        button('复制链接').wait_for()
        assert label('采集链接').input_value()!='https://192.168.12.3:8443'+c['link']
        button('关闭').click()
        page.locator('a[href="#corpora"]').first.click()
        upload('无表头语料', 'noheader.xlsx', 2)
        page.get_by_text('测试独立指令',exact=True).first.wait_for()
        button('创建采集任务').click()
        label('分配方式').select_option('random')
        label('完成目标').select_option('open')
        assert preview()['estimated']
        long_task=publish()
        assert long_task['goal']=='open' and long_task['allocation']=='random'
        button('关闭').click()
        page.locator('a[href="#corpora"]').first.click()
        label('组合选择 多列语料').check()
        label('组合选择 无表头语料').check()
        button('组合查看（2 库）').click()
        label('筛选术语').fill('FFT')
        label('跨页全选筛选结果').check()
        page.get_by_text('已选 40 条',exact=True).wait_for()
        button('下一页').click()
        expect(page.locator('.picker tbody input:checked')).to_have_count(15)
        button('批量停用').click()
        button('确认停用').click()
        expect(button('创建采集任务')).to_be_disabled(timeout=10000)
        button('批量启用').click()
        button('确认启用').click()
        expect(button('创建采集任务')).to_be_enabled(timeout=10000)
        label('搜索指令').fill('测试独立指令')
        label('跨页全选筛选结果').check()
        page.get_by_text('已选 41 条',exact=True).wait_for()
        button('创建采集任务').click()
        label('录音模式').select_option('quick')
        label('完成目标').select_option('coverage')
        label('分配方式').select_option('balanced')
        label('数据用途').select_option('train')
        label('候选标签来源').select_option('custom')
        page.get_by_role('checkbox',name='允许试录').uncheck()
        label('每条覆盖人数').fill('2')
        label('每人录音上限').fill('42')
        expect(button('预览任务')).to_be_disabled()
        label('每人录音上限').fill('20')
        multi=preview()
        assert [multi[k] for k in ('candidates','distinct','positions','min_people')]==[41,41,82,5]
        shot('multi-preview')
        task=publish()
        assert task['mode']=='quick' and not task['allow_trial'] and task['purpose']=='train'
        assert task['label_policy']=='custom' and task['item_count']==41 and len(task['corpus_ids'])==2
        button('关闭').click()
        button('创建采集任务').click()
        label('完成目标').select_option('total')
        label('总有效录音量').fill('13')
        label('表达方式').select_option('free')
        assert preview()['positions']==13
        small=publish()
        assert small['label_policy']=='manual'
        button('关闭').click()
        result['after_publish']=counts()
        result['multi']={k:multi[k] for k in ('distinct','positions','min_people')}
        assert result['after_publish']==dict(participants=0,assignments=0,campaigns=5)
        page.locator('[href="#home"]').first.click()
        page.get_by_text('有效覆盖',exact=True).wait_for()
        shot('overview')
        page.goto(base+'/admin#system')
        page.get_by_text('局域网采集',exact=True).wait_for()
        page.get_by_text('手机联通 · 待验证',exact=True).wait_for()
        page.locator('#invite-task').select_option(index=1)
        button('显示任务码').click()
        page.locator('img[alt="任务邀请二维码"]').wait_for()
        button('隐藏任务码').click()
        assert page.locator('img[alt="任务邀请二维码"]').count()==0
        shot('lan-simulated')
        page.goto(base+'/admin#home')
        page.get_by_text('有效覆盖',exact=True).wait_for()
        page.set_viewport_size(dict(width=360,height=740))
        shot('overview-small')
        assert not errors,errors
        b.close()
    return result

def main():
    assert (BUILD/'index.html').is_file(),'Run npm.cmd run build -- --outDir dist-admin in frontend first'
    OUT.mkdir(exist_ok=True,parents=True)
    sys.path.insert(0,str(ROOT))
    previous_temp=tempfile.tempdir
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        path=Path(tmp)
        os.environ.update(SCOPEVOICE_DATA_DIR=tmp,SCOPEVOICE_PUBLIC_ORIGIN='',TEMP=tmp,TMP=tmp)
        tempfile.tempdir=tmp
        from backend import db
        assert db.DATA==path
        db.DIST=BUILD
        from backend.main import app
        # Only this disposable test process presents a simulated LAN origin.
        from backend import lan
        def simulated():
            data=dict(running=True,verified=True,origin='https://192.168.12.3:8443',expires='2027-03-25',events=[],message='仅供隔离测试',ip='192.168.12.3',hostname='192.168.12.3',literal=True,match=True,valid=True,days=86,private_ca=True,issuer='ScopeVoice Lab · UI 模拟')
            return dict(data,**lan.sharing(data,'/check-device'))
        lan.status=simulated
        seed(path)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            base='http://127.0.0.1:'+str(sock.getsockname()[1])
            server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
            thread=threading.Thread(target=server.run,kwargs=dict(sockets=[sock]),daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:break
                    time.sleep(.1)
                assert server.started
                results=exercise(base,path)
                results['result']='PASS'
                content=json.dumps(results,ensure_ascii=False,indent=2)
                (OUT/'results.json').write_text(content,encoding='utf8')
                print(content)
            finally:
                server.should_exit=True
                thread.join(10)
                tempfile.tempdir=previous_temp

if __name__=='__main__':
    main()
