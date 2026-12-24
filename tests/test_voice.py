"""Run: python3 -m unittest tests.test_voice -v (isolated, no finance imports)."""
import sqlite3
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from api.voice import create_voice_app, load_voice_app, transcribe_speech, STT_API_VERSION
from api.auth import WebAuth, COOKIE, PRODUCTION_PUBLIC_ORIGIN


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = self.temp.name+'/voice.db'
        self.cfg = dict(VOICE_ENABLED='1', VOICE_PUBLIC_ORIGIN='https://voice.example',
                        AUTH_DB_PATH=self.temp.name+'/auth.db', ADMIN_USERNAME='owner', ADMIN_PASSWORD='test-password', VOICE_WORKER_SECRET='worker-test-'+'s'*40,
                        VOICE_SINGLE_INSTANCE='1', VOICE_INSTANCE_COUNT='1', VOICE_DB_PATH=self.path)
        self.auth = WebAuth(self.cfg)
        self.voice = create_voice_app(self.cfg, auth=self.auth)
        self.app = FastAPI()
        self.app.include_router(self.auth.router)
        self.app.mount('/api/voice', self.voice)
        self.client = TestClient(self.app, base_url='https://voice.example')
        self.headers = {'Origin':'https://voice.example'}
        self.worker = {'Authorization':'Bearer '+self.cfg['VOICE_WORKER_SECRET']}

    def tearDown(self):
        self.client.close()
        self.voice.state.voice_lock.close()
        self.temp.cleanup()

    def post(self, path, data=None, worker=False):
        return self.client.post('/api/voice'+path, json=data or {}, headers=self.worker if worker else self.headers)

    def login(self):
        r=self.client.post('/api/login', json={'username':'owner','password':'test-password'}, headers=self.headers)
        self.assertEqual(r.status_code,200)
        self.assertIn('HttpOnly',r.headers['set-cookie'])
        self.assertIn('Secure',r.headers['set-cookie'])

    def submit(self, key='test-idempotency-key', text='你好'):
        return self.post('/jobs', {'text':text,'idempotencyKey':key,'issuedAt':time.time()})

    def start(self, jid):
        lease=self.post('/worker/claim',worker=True).json()['job']
        self.assertEqual(lease['id'],jid)
        started=self.post('/worker/'+jid+'/start',{'lease':lease['lease']},True)
        self.assertEqual(started.status_code,200)
        return lease['lease']

    def test_default_disabled_and_configuration_fail_closed(self):
        disabled=TestClient(create_voice_app({'VOICE_ENABLED':'0'}))
        self.assertEqual(disabled.get('/status').status_code,404)
        disabled.close()
        for changes in ({'VOICE_WORKER_SECRET':'short'},{'VOICE_INSTANCE_COUNT':'2'},{'WEB_CONCURRENCY':'2'},{'VOICE_PUBLIC_ORIGIN':'http://voice.example'},{'VOICE_DB_PATH':'relative'}):
            with self.assertRaises(RuntimeError):create_voice_app({**self.cfg,**changes},auth=self.auth)
        with self.assertRaises(RuntimeError):create_voice_app(self.cfg,auth=self.auth)

    def test_default_on_when_voice_enabled_unset(self):
        cfg={k:v for k,v in self.cfg.items() if k!='VOICE_ENABLED'}
        cfg['VOICE_DB_PATH']=self.temp.name+'/default-on.db'
        voice=create_voice_app(cfg,auth=self.auth)
        self.addCleanup(voice.state.voice_lock.close)
        app=FastAPI();app.mount('/api/voice',voice)
        client=TestClient(app,base_url='https://voice.example')
        self.addCleanup(client.close)
        self.assertEqual(client.get('/api/voice/status').status_code,401)
        enabled=create_voice_app({**cfg,'VOICE_ENABLED':'1','VOICE_DB_PATH':self.temp.name+'/voice-enabled.db'},auth=self.auth)
        self.addCleanup(enabled.state.voice_lock.close)
        enabled_app=FastAPI();enabled_app.mount('/api/voice',enabled)
        enabled_client=TestClient(enabled_app,base_url='https://voice.example')
        self.addCleanup(enabled_client.close)
        self.assertEqual(enabled_client.get('/api/voice/status').status_code,401)

    def test_explicit_disable_turns_voice_off(self):
        disabled=TestClient(load_voice_app({**self.cfg,'VOICE_ENABLED':'0'},auth=self.auth))
        self.addCleanup(disabled.close)
        response=disabled.get('/status')
        self.assertEqual(response.status_code,404)
        self.assertEqual(response.json()['detail'],'voice disabled')

    def test_unset_settings_use_production_defaults_on_azure(self):
        data_dir=self.temp.name+'/azure-storage'
        cfg={'ADMIN_USERNAME':'owner','ADMIN_PASSWORD':'test-password'}
        with patch('api.auth.on_azure_app_service',return_value=True), patch('api.voice.on_azure_app_service',return_value=True), patch('api.auth.persistent_data_dir',return_value=data_dir), patch('api.voice.persistent_data_dir',return_value=data_dir):
            auth=WebAuth(cfg)
            self.assertEqual(auth.origin,PRODUCTION_PUBLIC_ORIGIN)
            self.assertEqual(auth.path,data_dir+'/auth.sqlite3')
            voice=create_voice_app(cfg,auth=auth)
            self.addCleanup(voice.state.voice_lock.close)
            app=FastAPI();app.include_router(auth.router);app.mount('/api/voice',voice)
            client=TestClient(app,base_url=PRODUCTION_PUBLIC_ORIGIN)
            self.addCleanup(client.close)
            self.assertEqual(client.get('/api/voice/status').status_code,401)
            self.assertTrue(Path(data_dir+'/voice.sqlite3').is_file())
            self.assertTrue(Path(data_dir+'/voice-worker.secret').is_file())
            override=create_voice_app({**cfg,'VOICE_ENABLED':'0'})
            self.assertIsNone(override.state.voice_lock)

    def test_generated_secret_persists_and_stays_private(self):
        generated_dir=Path(self.temp.name)/'generated'
        generated_dir.mkdir()
        cfg={k:v for k,v in self.cfg.items() if k!='VOICE_WORKER_SECRET'}
        cfg['VOICE_DB_PATH']=str(generated_dir/'voice.db')
        voice=create_voice_app(cfg,auth=self.auth)
        secret_path=generated_dir/'voice-worker.secret'
        secret=secret_path.read_text(encoding='ascii').strip()
        self.assertGreaterEqual(len(secret),32)
        self.assertTrue(secret.isascii())
        self.assertEqual(stat.S_IMODE(secret_path.stat().st_mode),0o600)
        self.assertNotEqual(secret,cfg['ADMIN_PASSWORD'])
        app=FastAPI();app.include_router(self.auth.router);app.mount('/api/voice',voice)
        client=TestClient(app,base_url='https://voice.example')
        login=client.post('/api/login',json={'username':'owner','password':'test-password'},headers=self.headers)
        self.assertEqual(login.status_code,200)
        status=client.get('/api/voice/status')
        self.assertEqual(status.status_code,200)
        self.assertNotIn(secret,status.text)
        self.assertNotIn(secret,login.text)
        worker={'Authorization':'Bearer '+secret}
        self.assertEqual(client.post('/api/voice/worker/claim',json={},headers=worker).status_code,200)
        self.assertEqual(client.post('/api/voice/worker/claim',json={},headers=self.worker).status_code,401)
        voice.state.voice_lock.close()
        client.close()
        restarted=create_voice_app(cfg,auth=self.auth)
        self.addCleanup(restarted.state.voice_lock.close)
        self.assertEqual(secret_path.read_text(encoding='ascii').strip(),secret)
        restarted_app=FastAPI();restarted_app.mount('/api/voice',restarted)
        restarted_client=TestClient(restarted_app,base_url='https://voice.example')
        self.addCleanup(restarted_client.close)
        self.assertEqual(restarted_client.post('/api/voice/worker/claim',json={},headers=worker).status_code,200)
        configured_dir=Path(self.temp.name)/'configured'
        configured_dir.mkdir()
        configured=create_voice_app({**self.cfg,'VOICE_DB_PATH':str(configured_dir/'voice.db')},auth=self.auth)
        self.addCleanup(configured.state.voice_lock.close)
        self.assertFalse((configured_dir/'voice-worker.secret').exists())
        configured_app=FastAPI();configured_app.mount('/api/voice',configured)
        configured_client=TestClient(configured_app,base_url='https://voice.example')
        self.addCleanup(configured_client.close)
        self.assertEqual(configured_client.post('/api/voice/worker/claim',json={},headers=self.worker).status_code,200)

    def test_local_missing_origin_fails_closed_without_breaking_load(self):
        with self.assertLogs('api.voice',level='ERROR'):
            disabled=TestClient(load_voice_app({'VOICE_DB_PATH':self.temp.name+'/local.db'},auth=self.auth))
        self.addCleanup(disabled.close)
        self.assertEqual(disabled.get('/status').status_code,404)

    def test_auth_origin_host_and_legacy_token_rejected(self):
        self.client.cookies.set('auth_token','valid_token_from_server')
        self.assertEqual(self.submit().status_code,401)
        self.assertEqual(self.client.post('/api/login',json={'username':'owner','password':'test-password'}).status_code,403)
        self.assertEqual(self.client.post('/api/login',json={'username':'owner','password':'test-password'},headers={'Origin':'https://evil.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/voice/status',headers={'Host':'evil.example'}).status_code,403)
        self.login()
        self.assertEqual(self.post('/worker/claim').status_code,401)
        self.assertEqual(self.client.post('/api/logout',headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/voice/status').status_code,401)

    def test_lifecycle_idempotency_and_no_second_dispatch(self):
        self.login()
        job=self.submit().json()
        self.assertEqual(self.submit().json()['id'],job['id'])
        self.assertEqual(self.submit(text='different').status_code,409)
        self.assertEqual(self.submit('another-idempotency-key').status_code,409)
        lease=self.start(job['id'])
        self.assertEqual(self.post('/worker/'+job['id']+'/start',{'lease':lease},True).status_code,409)
        self.assertIsNone(self.post('/worker/claim',worker=True).json()['job'])
        result={'lease':lease,'state':'done','reply':'你好，车主'}
        self.assertEqual(self.post('/worker/'+job['id']+'/result',result,True).status_code,200)
        self.assertEqual(self.post('/worker/'+job['id']+'/result',result,True).status_code,200)
        self.assertEqual(self.client.get('/api/voice/jobs/'+job['id']).json()['reply'],'你好，车主')
        with sqlite3.connect(self.path) as c:
            self.assertEqual(c.execute('SELECT text FROM jobs').fetchone()[0],'')
        with sqlite3.connect(self.cfg['AUTH_DB_PATH']) as c:
            self.assertNotEqual(c.execute('SELECT token FROM web_sessions').fetchone()[0],self.client.cookies[COOKIE])
            c.execute("UPDATE web_sessions SET username='other-user'")
        self.assertEqual(self.client.get('/api/voice/jobs/'+job['id']).status_code,404)

    def test_expiry_no_requeue_and_stale_input(self):
        self.login()
        stale=self.post('/jobs',{'text':'hello','idempotencyKey':'test-expired-request','issuedAt':time.time()-60})
        self.assertEqual(stale.status_code,409)
        jid=self.submit().json()['id']
        lease=self.post('/worker/claim',worker=True).json()['job']['lease']
        with sqlite3.connect(self.path) as c:c.execute('UPDATE jobs SET expires=?',(time.time()-1,))
        self.assertEqual(self.post('/worker/'+jid+'/start',{'lease':lease},True).status_code,409)
        self.assertIsNone(self.post('/worker/claim',worker=True).json()['job'])
        self.assertEqual(self.client.get('/api/voice/jobs/'+jid).json()['state'],'expired')

    def test_login_throttle_and_input_bounds(self):
        for _ in range(10):
            self.assertEqual(self.client.post('/api/login',json={'username':'owner','password':'wrong'},headers=self.headers).status_code,401)
        self.assertEqual(self.client.post('/api/login',json={'username':'owner','password':'test-password'},headers=self.headers).status_code,429)
        self.assertEqual(self.client.post('/api/login',content='x'*5000,headers={**self.headers,'Content-Type':'application/json'}).status_code,413)

    def test_website_session_expiry_and_cancel(self):
        self.login()
        self.assertEqual(self.client.get('/api/session').status_code,200)
        jid=self.submit().json()['id']
        lease=self.post('/worker/claim',worker=True).json()['job']['lease']
        self.assertEqual(self.post('/jobs/'+jid+'/cancel').status_code,200)
        self.assertEqual(self.post('/worker/'+jid+'/start',{'lease':lease},True).status_code,409)
        self.assertEqual(self.client.get('/api/voice/jobs/'+jid).json()['state'],'cancelled')
        with sqlite3.connect(self.cfg['AUTH_DB_PATH']) as c:
            c.execute('UPDATE web_sessions SET expires=?',(time.time()-1,))
        self.assertEqual(self.client.get('/api/session').status_code,401)
        self.assertEqual(self.submit('after-session-expired').status_code,401)


    def test_atomic_competing_claims_and_preload_guard(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        self.login()
        jid=self.submit().json()['id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed=list(pool.map(lambda _:self.post('/worker/claim',worker=True).json()['job'],range(2)))
        self.assertEqual(sum(job is not None for job in claimed),1)
        self.assertEqual(next(job['id'] for job in claimed if job),jid)
        with patch('api.voice.os.getpid',return_value=-1):
            self.assertEqual(self.client.get('/api/voice/status').status_code,503)
        with self.assertLogs('api.voice',level='ERROR') as logs:
            disabled=TestClient(load_voice_app({**self.cfg,'VOICE_WORKER_SECRET':'short'},auth=self.auth))
        self.assertEqual(disabled.get('/status').status_code,404)
        self.assertTrue(any('independent strong worker credential required' in line for line in logs.output))
        disabled.close()

    def test_cookie_replay_after_logout_and_password_source(self):
        self.login()
        token = self.client.cookies[COOKIE]
        self.assertEqual(self.client.post('/api/logout', headers=self.headers).status_code, 200)
        self.client.cookies.set(COOKIE, token)
        self.assertEqual(self.client.get('/api/session').status_code, 401)
        self.assertEqual(self.submit().status_code, 401)
        self.assertEqual(self.client.post('/api/login', json={'username':'admin','password':'littleredfloweradmin'}, headers=self.headers).status_code,401)
        self.login()

    def test_running_cancel_and_bad_lease_cannot_revive(self):
        self.login()
        jid=self.submit().json()['id']
        lease=self.start(jid)
        self.assertEqual(self.post('/worker/'+jid+'/start', {'lease':{}}, True).status_code,400)
        self.assertEqual(self.post('/jobs/'+jid+'/cancel').status_code,200)
        self.assertEqual(self.post('/worker/'+jid+'/result',{'lease':lease,'reply':'too late','state':'done'},True).status_code,409)
        self.assertEqual(self.client.get('/api/voice/jobs/'+jid).json()['state'],'cancelled')
        self.assertIsNone(self.post('/worker/claim',worker=True).json()['job'])

    def test_payload_limits_rate_and_worker_identity_separation(self):
        self.login()
        self.assertEqual(self.submit(text='x'*4001).status_code,400)
        self.assertEqual(self.client.post('/api/voice/jobs',content='x'*25000,headers={**self.headers,'Content-Type':'application/json'}).status_code,413)
        self.assertEqual(self.client.get('/api/voice/status',headers={'Origin':'https://evil.example'}).status_code,403)
        machine=TestClient(self.app,base_url='https://voice.example')
        self.assertEqual(machine.get('/api/voice/status',headers=self.worker).status_code,401)
        machine.close()
        for i in range(12):
            jid=self.submit('rate-key-for-job-'+str(i)).json()['id']
            self.assertEqual(self.post('/jobs/'+jid+'/cancel').status_code,200)
        self.assertEqual(self.submit('rate-over-limit-job').status_code,429)

    def test_persist_restart_and_expired_result(self):
        self.login()
        jid=self.submit().json()['id']
        lease=self.start(jid)
        self.voice.state.voice_lock.close()
        self.voice=create_voice_app(self.cfg,auth=self.auth)
        self.app=FastAPI();self.app.include_router(self.auth.router);self.app.mount('/api/voice',self.voice)
        cookies=dict(self.client.cookies)
        self.client.close();self.client=TestClient(self.app,base_url='https://voice.example',cookies=cookies)
        self.assertEqual(self.client.get('/api/voice/jobs/'+jid).json()['state'],'running')
        self.assertIsNone(self.post('/worker/claim',worker=True).json()['job'])
        with sqlite3.connect(self.path) as c:c.execute('UPDATE jobs SET expires=?',(time.time()-1,))
        self.assertEqual(self.post('/worker/'+jid+'/result',{'lease':lease,'reply':'late','state':'done'},True).status_code,409)

    def test_tts_requires_session_and_origin(self):
        self.assertEqual(self.post('/tts', {'text':'你好'}).status_code, 401)
        self.login()
        self.assertEqual(self.client.post('/api/voice/tts', json={'text':'你好'}).status_code, 403)
        self.assertEqual(self.client.post('/api/voice/tts', json={'text':'你好'}, headers={'Origin':'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/api/voice/status', headers={'Host':'evil.example'}).status_code, 403)

    def test_tts_rejects_invalid_text_voice_and_rate(self):
        self.login()
        self.assertEqual(self.post('/tts', {'text':'   '}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'x'*2501}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'https://example.com'}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'你好','voice':'en-US-JennyNeural'}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'你好','rate':'+80%'}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'你好','rate':'fast'}).status_code, 400)
        self.assertEqual(self.post('/tts', {'text':'你好','rate':'-31%'}).status_code, 400)

    def test_tts_mocked_synthesis_and_status_voices(self):
        self.login()
        status=self.client.get('/api/voice/status').json()
        self.assertEqual(status['defaultTtsVoice'], 'zh-CN-YunxiNeural')
        self.assertEqual([voice['id'] for voice in status['ttsVoices']], ['zh-CN-YunxiNeural','zh-CN-YunjianNeural','zh-CN-YunyangNeural','zh-CN-XiaoxiaoNeural','zh-CN-XiaoyiNeural'])
        captured={}
        async def fake(text, voice, rate, timeout=25):
            captured['args']=(text, voice, rate)
            return b'ID3fake-mp3'
        with patch('api.voice.synthesize_edge_tts', fake):
            response=self.post('/tts', {'text':'你好 **世界** 见 [文档](https://example.com/a) https://bare.example `code` #标题'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['content-type'].startswith('audio/mpeg'))
        self.assertEqual(response.content, b'ID3fake-mp3')
        self.assertEqual(response.headers.get('cache-control'), 'no-store')
        self.assertEqual(captured['args'][1:], ('zh-CN-YunxiNeural', '+0%'))
        self.assertEqual(captured['args'][0], '你好 世界 见 文档 code 标题')
        with patch('api.voice.synthesize_edge_tts', fake):
            chosen=self.post('/tts', {'text':'再见','voice':'zh-CN-XiaoxiaoNeural','rate':'-10%'})
        self.assertEqual(chosen.status_code, 200)
        self.assertEqual(captured['args'], ('再见', 'zh-CN-XiaoxiaoNeural', '-10%'))

    def test_tts_upstream_error_returns_502_without_disabling_voice(self):
        self.login()
        async def boom(*args, **kwargs):
            raise RuntimeError('upstream failed')
        with patch('api.voice.synthesize_edge_tts', boom):
            response=self.post('/tts', {'text':'你好'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()['detail'], '语音合成暂时不可用')
        self.assertEqual(self.client.get('/api/voice/status').status_code, 200)
        self.assertEqual(self.submit('tts-still-works-key').status_code, 200)

    def stt_app(self, **extra):
        cfg={**self.cfg, 'VOICE_DB_PATH': self.temp.name+'/stt-'+str(len(extra))+'-'+str(time.time_ns())+'.db',
             'VOICE_STT_DEPLOYMENT':'gpt-transcribe', 'VOICE_STT_ENDPOINT':'https://littleredflower-stt.openai.azure.com',
             'VOICE_STT_API_KEY':'stt-test-key', **extra}
        voice=create_voice_app(cfg, auth=self.auth)
        self.addCleanup(voice.state.voice_lock.close)
        app=FastAPI();app.include_router(self.auth.router);app.mount('/api/voice', voice)
        client=TestClient(app, base_url='https://voice.example')
        self.addCleanup(client.close)
        return client

    def login_client(self, client):
        response=client.post('/api/login', json={'username':'owner','password':'test-password'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)

    def post_stt(self, client, body=b'x'*128, content_type='audio/webm', origin=True):
        headers={'Content-Type': content_type}
        if origin:
            headers.update(self.headers)
        return client.post('/api/voice/stt', content=body, headers=headers)

    def test_stt_requires_session_and_origin(self):
        client=self.stt_app()
        self.assertEqual(self.post_stt(client).status_code, 401)
        self.login_client(client)
        self.assertEqual(self.post_stt(client, origin=False).status_code, 403)
        self.assertEqual(client.post('/api/voice/stt', content=b'x'*128, headers={'Origin':'https://evil.example','Content-Type':'audio/webm'}).status_code, 403)

    def test_stt_rejects_too_large_unsupported_and_unconfigured(self):
        client=self.stt_app()
        self.login_client(client)
        self.assertEqual(self.post_stt(client, body=b'x'*(4*1024*1024+1)).status_code, 413)
        self.assertEqual(self.post_stt(client, content_type='audio/ogg').status_code, 415)
        self.assertEqual(self.post_stt(client, content_type='application/json').status_code, 415)
        westus=self.stt_app(VOICE_STT_ENDPOINT='', VOICE_STT_API_KEY='',
                            AZURE_OPENAI_ENDPOINT='https://example.openai.azure.com', AZURE_OPENAI_API_KEY='westus-key')
        self.login_client(westus)
        missing=self.post_stt(westus)
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.json()['detail'], '语音识别尚未配置')
        self.assertFalse(westus.get('/api/voice/status').json()['stt'])
        no_key=self.stt_app(VOICE_STT_API_KEY='')
        self.login_client(no_key)
        self.assertEqual(self.post_stt(no_key).status_code, 503)
        self.assertTrue(client.get('/api/voice/status').json()['stt'])

    def test_stt_success_and_upstream_failure_are_mocked(self):
        client=self.stt_app()
        self.login_client(client)
        captured={}
        async def fake(audio, filename, content_type, endpoint, api_key, deployment, timeout=30):
            captured['args']=(audio, filename, content_type, endpoint, deployment)
            captured['key_set']=bool(api_key)
            return '你好白总'
        with patch('api.voice.transcribe_speech', fake):
            response=self.post_stt(client, body=b'webm-audio-bytes-'+b'x'*80, content_type='audio/webm;codecs=opus')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'text':'你好白总'})
        self.assertEqual(response.headers.get('cache-control'), 'no-store')
        self.assertEqual(captured['args'][1], 'audio.webm')
        self.assertEqual(captured['args'][3:], ('https://littleredflower-stt.openai.azure.com', 'gpt-transcribe'))
        self.assertTrue(captured['key_set'])
        self.assertNotIn('stt-test-key', response.text)
        defaulted=self.stt_app(VOICE_STT_DEPLOYMENT='')
        self.login_client(defaulted)
        with patch('api.voice.transcribe_speech', fake):
            self.assertEqual(self.post_stt(defaulted).status_code, 200)
        self.assertEqual(captured['args'][4], 'gpt-transcribe')
        async def boom(*args, **kwargs):
            raise RuntimeError('upstream failed')
        with patch('api.voice.transcribe_speech', boom):
            failed=self.post_stt(client, content_type='audio/mp4')
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.json()['detail'], '语音识别暂时不可用')
        self.assertEqual(client.get('/api/voice/status').status_code, 200)
        job=client.post('/api/voice/jobs', json={'text':'你好','idempotencyKey':'stt-still-works-key','issuedAt':time.time()}, headers=self.headers)
        self.assertEqual(job.status_code, 200)

    def test_transcribe_speech_request_shape(self):
        import asyncio
        captured={}
        class FakeTranscriptions:
            def create(self, **kwargs):
                captured['create']=kwargs
                return type('R', (), {'text':' 你好 '})()
        class FakeClient:
            def __init__(self, **kwargs):
                captured['client']=kwargs
                self.audio=type('A', (), {'transcriptions': FakeTranscriptions()})()
        with patch('openai.AzureOpenAI', FakeClient):
            text=asyncio.run(transcribe_speech(b'abc123', 'audio.webm', 'audio/webm;codecs=opus',
                                               'https://littleredflower-stt.openai.azure.com/', 'secret-key', 'gpt-transcribe'))
        self.assertEqual(text, '你好')
        self.assertEqual(captured['client']['azure_endpoint'], 'https://littleredflower-stt.openai.azure.com')
        self.assertEqual(captured['client']['api_version'], STT_API_VERSION)
        self.assertEqual(captured['client']['api_version'], '2025-03-01-preview')
        self.assertEqual(captured['create']['model'], 'gpt-transcribe')
        self.assertEqual(captured['create']['language'], 'zh')
        self.assertEqual(captured['create']['file'][0], 'audio.webm')
        self.assertEqual(captured['create']['file'][2], 'audio/webm')
        self.assertNotIn('secret-key', str(captured['create']))

if __name__=='__main__':unittest.main()
