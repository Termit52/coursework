import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app


class StorageTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "DATABASE", str(Path(folder)/"test.sqlite3")))
        with app.database() as db:
            db.executescript((app.ROOT/"schema.sql").read_text())
        self.client = TestClient(app.app)

    def signin(self, login):
        data = {"login":login,"password":"demo-password"}
        self.assertEqual(self.client.post("/api/register",json=data).status_code,201)
        self.assertEqual(self.client.post("/api/login",json=data).status_code,200)

    def test_filename(self):
        self.assertEqual(app.filename(" План.txt "), "План.txt")
        for invalid in ("", "a/b", "x"*121):
            with self.assertRaises(app.HTTPException):
                app.filename(invalid)

    def test_lifecycle(self):
        self.signin("first")
        url = "/api/files"
        payload = {"file":("План.txt", b"sample")}
        key = self.client.post(url,files=payload).json()["id"]
        self.assertEqual(self.client.post(url,files=payload).status_code,409)
        path = f"{url}/{key}"
        self.assertEqual(self.client.get(path).content,b"sample")
        self.assertEqual(self.client.patch(path,json={"name":"Итог.txt"}).status_code,200)
        self.assertEqual(self.client.get(url,params={"q":"ИТОГ"}).json()["total"],1)
        self.assertEqual(self.client.delete(path).status_code,200)
        self.assertEqual(self.client.get(path).status_code,404)

    def test_isolation(self):
        self.assertEqual(self.client.get("/api/files").status_code,401)
        self.signin("first")
        key = self.client.post("/api/files",files={"file":("a.txt",b"a")}).json()["id"]
        self.client.post("/api/logout")
        self.assertEqual(self.client.get("/api/files").status_code,401)
        self.signin("second")
        self.assertEqual(self.client.get("/api/files").json()["total"],0)
        path = f"/api/files/{key}"
        self.assertEqual(self.client.get(path).status_code,404)
        self.assertEqual(self.client.patch(path,json={"name":"b"}).status_code,404)
        self.assertEqual(self.client.delete(path).status_code,404)

    def test_limits_and_pages(self):
        self.signin("tester")
        self.assertEqual(self.client.post("/api/files",files={"file":("big",b"x"*(app.LIMIT+1))}).status_code,413)
        for i in range(11):
            self.client.post("/api/files",files={"file":(str(i),b"")})
        self.assertEqual(len(self.client.get("/api/files?page=2").json()["items"]),1)
