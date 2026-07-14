import os
import tempfile
import pytest

from app import create_app


@pytest.fixture()
def app():
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    app = create_app({'TESTING': True, 'DATABASE': path, 'SECRET_KEY': 'test-secret'})
    yield app
    os.unlink(path)


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, username='manager', password='Brew123!'):
    return client.post('/api/login', json={'username': username, 'password': password})


def create_sample_order(client):
    menu = client.get('/api/menu').get_json()['items']
    latte = next(i for i in menu if i['name'] == 'Latte')
    croissant = next(i for i in menu if i['name'] == 'Butter Croissant')
    response = client.post('/api/orders', json={'items': [
        {'menu_item_id': latte['id'], 'quantity': 1, 'notes': 'oat milk'},
        {'menu_item_id': croissant['id'], 'quantity': 1, 'notes': 'warmed'},
    ]})
    return response


def test_01_valid_manager_login(client):
    response = login(client)
    assert response.status_code == 200
    assert response.get_json()['user']['role'] == 'manager'


def test_02_invalid_login_rejected(client):
    response = login(client, 'manager', 'wrong')
    assert response.status_code == 401
    assert 'Invalid username' in response.get_json()['error']


def test_03_disabled_account_rejected(client):
    response = login(client, 'disabled', 'Brew123!')
    assert response.status_code == 403
    assert 'disabled' in response.get_json()['error'].lower()


def test_04_role_based_access_denied(client):
    assert login(client, 'cashier').status_code == 200
    response = client.get('/api/audit')
    assert response.status_code == 403


def test_05_dashboard_metrics_load(client):
    login(client)
    response = client.get('/api/dashboard')
    assert response.status_code == 200
    data = response.get_json()
    assert set(['active_orders','completed_today','daily_sales','low_stock']).issubset(data)


def test_06_empty_order_rejected(client):
    login(client)
    response = client.post('/api/orders', json={'items': []})
    assert response.status_code == 400
    assert 'at least one' in response.get_json()['error']


def test_07_order_created_with_unique_number_and_totals(client):
    login(client)
    response = create_sample_order(client)
    assert response.status_code == 201
    order = response.get_json()['order']
    assert order['order_no'].startswith('BF-')
    assert order['subtotal'] == 7.75
    assert order['tax'] == 0.54
    assert order['total'] == 8.29


def test_08_kitchen_status_progression(client):
    login(client)
    order_id = create_sample_order(client).get_json()['order']['id']
    first = client.patch(f'/api/orders/{order_id}/status', json={'status': 'In Preparation'})
    second = client.patch(f'/api/orders/{order_id}/status', json={'status': 'Ready'})
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.get_json()['status'] == 'Ready'


def test_09_payment_before_ready_rejected(client):
    login(client)
    order = create_sample_order(client).get_json()['order']
    response = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']})
    assert response.status_code == 409
    assert 'ready' in response.get_json()['error'].lower()


def test_10_insufficient_payment_rejected(client):
    login(client)
    order = create_sample_order(client).get_json()['order']
    client.patch(f"/api/orders/{order['id']}/status", json={'status': 'Ready'})
    response = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Cash', 'amount': 5.00})
    assert response.status_code == 400
    assert '$8.29' in response.get_json()['error']


def test_11_successful_payment_generates_receipt(client):
    login(client)
    order = create_sample_order(client).get_json()['order']
    client.patch(f"/api/orders/{order['id']}/status", json={'status': 'Ready'})
    response = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']})
    assert response.status_code == 200
    receipt = response.get_json()['receipt']
    assert receipt['order_no'] == order['order_no']
    assert receipt['method'] == 'Card'
    assert receipt['total'] == 8.29


def test_12_inventory_decreases_and_low_stock_alerts(client):
    login(client)
    before = client.get('/api/inventory').get_json()['items']
    oat_before = next(i for i in before if i['name'] == 'Oat Milk')['quantity']
    order = create_sample_order(client).get_json()['order']
    client.patch(f"/api/orders/{order['id']}/status", json={'status': 'Ready'})
    paid = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']}).get_json()
    after = client.get('/api/inventory').get_json()['items']
    oat_after = next(i for i in after if i['name'] == 'Oat Milk')['quantity']
    assert oat_after == oat_before - 1
    assert any(i['name'] == 'Oat Milk' for i in paid['low_stock'])


def test_13_duplicate_payment_rejected(client):
    login(client)
    order = create_sample_order(client).get_json()['order']
    client.patch(f"/api/orders/{order['id']}/status", json={'status': 'Ready'})
    first = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']})
    second = client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']})
    assert first.status_code == 200
    assert second.status_code == 409


def test_14_audit_log_records_key_actions(client):
    login(client)
    order = create_sample_order(client).get_json()['order']
    client.patch(f"/api/orders/{order['id']}/status", json={'status': 'Ready'})
    client.post(f"/api/orders/{order['id']}/payment", json={'method': 'Card', 'amount': order['total']})
    logs = client.get('/api/audit').get_json()['logs']
    actions = {l['action'] for l in logs}
    assert {'LOGIN_SUCCESS','ORDER_SUBMITTED','ORDER_STATUS_UPDATED','PAYMENT_RECORDED'}.issubset(actions)


def test_15_logout_ends_session(client):
    login(client)
    assert client.post('/api/logout').status_code == 200
    assert client.get('/api/dashboard').status_code == 401
