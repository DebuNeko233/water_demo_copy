"""旧功能集成测试也通过普通登录接口建立会话。"""


def sign_in(client, password='LegacyTest42'):
    configured = client.get('/api/users/status').json()['admin_configured']
    response = (client.post('/api/users/login',json={'username':'admin','password':password})
                if configured else client.post('/api/users/setup',json={'password':password}))
    assert response.status_code == 200, response.text
    return response.json()['admin_token']
