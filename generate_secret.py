#!/usr/bin/env python3
"""Генерирует случайный WEBHOOK_SECRET для безопасности."""

import secrets

def generate_webhook_secret(length=40):
    """Генерирует криптографически безопасный ключ."""
    return secrets.token_urlsafe(length)

if __name__ == "__main__":
    secret = generate_webhook_secret()
    print(f"\n🔐 NEW WEBHOOK_SECRET:\n{secret}\n")
    print("1. Скопируй этот ключ")
    print("2. Вставь в Render Dashboard → Settings → Environment → WEBHOOK_SECRET")
    print("3. Также обнови в Anveo Call Flow HTTP параметр 'key'")
    print(f"\nТовой текущей Anveo URL будет:\nkey={secret}\n")
