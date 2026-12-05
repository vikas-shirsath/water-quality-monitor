import base64
import json
import os
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from threading import local
from urllib.parse import parse_qs
from uuid import uuid4

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main


@pytest.fixture
def alert_session(monkeypatch):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set TEST_DATABASE_URL to a disposable PostgreSQL database')
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        main.Base.metadata.create_all(connection)
        session = sessionmaker(bind=connection, expire_on_commit=False, join_transaction_mode='create_savepoint')
        monkeypatch.setattr(main, 'Session', session)
        yield session
        transaction.rollback()
    engine.dispose()


@pytest.mark.parametrize('outcome', ['accepted', 'oauth_error', 'quota_error'])
def test_readings_send_and_record_each_gmail_result(monkeypatch, alert_session, outcome):
    monkeypatch.setattr(main, '_gmail_worker', local())
    for field in ('gmail_client_id', 'gmail_client_secret', 'gmail_refresh_token'):
        monkeypatch.setattr(main.settings, field, 'test-' + field)
    monkeypatch.setattr(main.settings, 'alert_email_to', 'recipient@example.com')
    monkeypatch.setattr(main.settings, 'gmail_sender_email', 'sender@example.com')
    monkeypatch.setattr(main, 'model_assessment', lambda _: {'prediction': 'Poor', 'score': 83.0})
    subjects = []
    current_outcome = outcome

    def google_response(session, request, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.headers['Content-Type'] = 'application/json'
        if request.url == 'https://oauth2.googleapis.com/token':
            fields = parse_qs(request.body)
            assert fields[b'refresh_token'] == [b'test-gmail_refresh_token']
            body = {'access_token': 'test-access', 'expires_in': 3600, 'token_type': 'Bearer'}
            if current_outcome == 'oauth_error':
                response.status_code = 400
                body = {'error': 'invalid_grant'}
        else:
            assert request.url == 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'
            assert request.headers['Authorization'] == 'Bearer test-access'
            raw = base64.urlsafe_b64decode(json.loads(request.body)['raw'])
            message = BytesParser(policy=policy.default).parsebytes(raw)
            assert message['To'] == 'recipient@example.com'
            assert message['From'] == 'sender@example.com'
            subjects.append(str(message['Subject']))
            body = {'id': 'test-message'}
            if current_outcome == 'quota_error':
                response.status_code = 403
                body = {'error': {'message': 'Daily sending limit exceeded'}}
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests.Session, 'send', google_response)
    device = 'gmail-test-' + uuid4().hex
    payload = {'device_id': device, 'ph': 6, 'tds': 600, 'turbidity': 2, 'temperature': 25}
    client = TestClient(main.app)
    for _ in range(2):
        assert client.post('/api/readings', json=payload).status_code == 201
    with alert_session.begin() as db:
        alerts = db.scalars(select(main.AlertRow).where(main.AlertRow.device_id == device)).all()
        assert len(alerts) == 6
        assert {a.parameter for a in alerts} == {'ph', 'tds', 'model'}
        assert all(a.resolved_at is None and a.email_last_attempt_at for a in alerts)
        if outcome == 'accepted':
            assert all(a.email_sent_at and a.email_last_error is None for a in alerts)
        else:
            expected = 'invalid_grant' if outcome == 'oauth_error' else 'Daily sending limit exceeded'
            assert all(a.email_sent_at is None and expected in a.email_last_error for a in alerts)
        assert len(set(subjects)) == (0 if outcome == 'oauth_error' else 6)

        if outcome == 'quota_error':
            for alert in alerts:
                alert.email_last_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    if outcome == 'quota_error':
        current_outcome = 'accepted'
        monkeypatch.setattr(main, 'model_assessment', lambda _: None)
        assert client.post('/api/readings', json={**payload, 'ph': 7, 'tds': 200}).status_code == 201
        with alert_session() as db:
            alerts = db.scalars(select(main.AlertRow).where(main.AlertRow.device_id == device)).all()
            assert sum(bool(a.email_sent_at and a.email_last_error is None) for a in alerts) == 5
