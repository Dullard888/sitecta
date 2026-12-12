"""Redact credentials before user-visible diagnostics and event history."""
from __future__ import annotations
import os
import re

def redact(value: object) -> str:
    text = str(value or '')
    for name, secret in os.environ.items():
        if len(secret) >= 6 and any(x in name.upper() for x in ('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY', 'WEBHOOK', 'PROXY_URL')):
            text = text.replace(secret, '[скрыто]')
    text = re.sub(r'(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+', r'\1[скрыто]', text)
    text = re.sub(r'(?i)([?&](?:key|token|api_key|access_token|secret)=)[^&\s]+', r'\1[скрыто]', text)
    text = re.sub(r'(https?://)[^/@\s]+:[^/@\s]+@', r'\1[скрыто]@', text)
    text = re.sub(r'(?i)(/rest/\d+/)[^/\s]+', r'\1[скрыто]', text)
    text = re.sub(r'(?i)((?:api_key|access_token|bot_token|secret|password)\s*[:=]\s*)[^\s,;&]+', r'\1[скрыто]', text)
    text = re.sub(r'(socks5?://)[^/@\s]+:[^/@\s]+@', r'\1[скрыто]@', text)
    return text

def user_error(value: object) -> str:
    text = redact(value).strip()
    if 'Traceback (most recent call last)' in text:
        return 'Операция завершилась с ошибкой. Откройте раздел «Система» и повторите проверку.'
    text = re.sub(r'^[A-Za-z]+(?:Error|Exception):\s*', '', text)
    network_errors = {
        'All connection attempts failed': 'Не удалось соединиться с сервером. Проверьте подключение к интернету и адрес сервиса.',
        'Connection refused': 'Сервер отклонил подключение. Проверьте адрес сервиса и его доступность.',
        'Server disconnected without sending a response.': 'Сервер закрыл соединение без ответа. Повторите попытку позже.',
        'timed out': 'Время ожидания ответа истекло. Проверьте соединение и повторите попытку.',
    }
    for original, translated in network_errors.items():
        if text.casefold() == original.casefold(): return translated
    return text[:1200] or 'Не удалось выполнить действие. Повторите попытку или откройте «Систему».'
