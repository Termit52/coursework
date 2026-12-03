"""Создать примеры в отдельном проверочном аккаунте через работающий API."""
import argparse
import getpass
import httpx

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--login", default="reviewer")
    args = parser.parse_args()
    credentials = {"login":args.login,"password":getpass.getpass("Пароль (от 8 символов): ")}
    with httpx.Client(trust_env=False,base_url=args.url) as client:
        response = client.post("/api/register", json=credentials)
        if response.status_code != 409:
            response.raise_for_status()
        client.post("/api/login", json=credentials).raise_for_status()
        for name, body in {"План защиты.txt":"Введение, демонстрация, выводы.",
                           "Расписание.csv":"Этап,День\nЗащита,Пятница"}.items():
            response = client.post("/api/files", files={"file":(name, body.encode())})
            if response.status_code != 409:
                response.raise_for_status()
