"""Website login regression checks, independent of finance and voice setup."""
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import COOKIE, PRODUCTION_PUBLIC_ORIGIN, WebAuth, persistent_data_dir


class WebAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def client(self, origin=None, local=False):
        cfg = {'AUTH_DB_PATH': self.temp.name+'/auth.db'}
        if origin:
            cfg['AUTH_PUBLIC_ORIGIN'] = origin
        if local:
            cfg['VOICE_LOCAL_TEST'] = '1'
        app = FastAPI()
        app.include_router(WebAuth(cfg).router)
        client = TestClient(app, base_url='http://site.example')
        self.addCleanup(client.close)
        return client

    def login(self, client, origin='https://site.example', **headers):
        return client.post('/api/login', json={
            'username': 'admin', 'password': 'littleredfloweradmin'
        }, headers={'Origin': origin, **headers})

    def test_https_origin_on_http_backend_login_session_logout(self):
        client = self.client()
        response = self.login(client)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Secure', response.headers['set-cookie'])
        self.assertIn('HttpOnly', response.headers['set-cookie'])
        self.assertIn('SameSite=strict', response.headers['set-cookie'])
        # The browser uses HTTPS; the test backend URL deliberately uses HTTP.
        client.cookies.set(COOKIE, response.cookies[COOKIE])
        self.assertEqual(client.get('/api/session').json(), {'username': 'admin'})
        self.assertEqual(client.post('/api/logout', headers={
            'Origin': 'https://site.example'
        }).status_code, 200)
        self.assertEqual(client.get('/api/session').status_code, 401)

    def test_cross_origin_missing_origin_and_http_origin_rejected(self):
        client = self.client()
        for origin in ('https://evil.example', 'http://site.example', 'null',
                       'https://site.example.evil', 'https://site.example:444',
                       'https://site.example/path'):
            with self.subTest(origin=origin):
                self.assertEqual(self.login(client, origin).status_code, 403)
                self.assertEqual(client.post('/api/logout', headers={
                    'Origin': origin
                }).status_code, 403)
        self.assertEqual(client.post('/api/login', json={}).status_code, 403)
        self.assertEqual(client.post('/api/logout').status_code, 403)

    def test_forwarded_headers_cannot_authorize_another_origin(self):
        client = self.client()
        self.assertEqual(self.login(client, 'https://evil.example', **{
            'X-Forwarded-Host': 'evil.example',
            'X-Forwarded-Proto': 'https',
            'Forwarded': 'host=evil.example;proto=https',
        }).status_code, 403)
        self.assertEqual(self.login(client, **{
            'X-Forwarded-Host': 'evil.example', 'X-Forwarded-Proto': 'http'
        }).status_code, 200)

    def test_configured_origin_and_host_remain_strict(self):
        client = self.client(origin='https://configured.example')
        self.assertEqual(self.login(client).status_code, 403)
        self.assertEqual(self.login(client, 'https://configured.example').status_code, 403)
        self.assertEqual(self.login(client, 'https://configured.example',
                                    Host='configured.example').status_code, 200)
        self.assertEqual(self.login(client, Host='evil.example').status_code, 403)

    def test_bad_password_still_returns_401(self):
        client = self.client()
        response = client.post('/api/login', json={
            'username': 'admin', 'password': 'wrong'
        }, headers={'Origin': 'https://site.example'})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('set-cookie', response.headers)

    def test_explicit_local_test_retains_http(self):
        client = self.client(local=True)
        self.assertEqual(self.login(client, 'http://site.example').status_code, 200)

    def test_azure_defaults_origin_and_persistent_auth_db(self):
        data_dir = self.temp.name+'/azure-storage'
        with patch('api.auth.on_azure_app_service', return_value=True), patch('api.auth.persistent_data_dir', return_value=data_dir):
            auth = WebAuth({})
            self.assertEqual(auth.origin, PRODUCTION_PUBLIC_ORIGIN)
            self.assertEqual(auth.path, data_dir+'/auth.sqlite3')
            app = FastAPI()
            app.include_router(auth.router)
            client = TestClient(app, base_url=PRODUCTION_PUBLIC_ORIGIN)
            self.addCleanup(client.close)
            self.assertEqual(self.login(client, PRODUCTION_PUBLIC_ORIGIN).status_code, 200)
            self.assertEqual(self.login(client, 'https://site.example').status_code, 403)

    def test_explicit_origin_and_db_path_override_defaults(self):
        auth = WebAuth({
            'AUTH_PUBLIC_ORIGIN': 'https://configured.example',
            'AUTH_DB_PATH': self.temp.name+'/override-auth.db',
        })
        self.assertEqual(auth.origin, 'https://configured.example')
        self.assertEqual(auth.path, self.temp.name+'/override-auth.db')

    def test_local_auth_db_default_stays_in_project_storage(self):
        self.assertTrue(persistent_data_dir().endswith('/storage'))
        self.assertFalse(persistent_data_dir().startswith('/home/data'))


if __name__ == '__main__':
    unittest.main()
