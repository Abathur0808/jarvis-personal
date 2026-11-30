"""Import only private default-profile memories from a verified local backup."""
from __future__ import annotations
import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
from pair_cloud_device import ORIGIN, read

FIELDS = ("key","value","category","confidence","status","source","created_at",
          "updated_at","kind","importance","epistemic","valid_from","valid_to",
          "last_confirmed_at","archived_at")
SECRET = re.compile(
    r"(?i)(password|contrase[nñ]a|api[_ -]?key|client[_ -]?secret|"
    r"access[_ -]?token|bearer\s|private[_ -]?key|clave[_ -]?secreta|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gsk_|AIza|sk-[A-Za-z0-9])\S{12,})"
)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        record = read()
        if record["origin"] != ORIGIN or not re.fullmatch(r"g_[a-f0-9]{64}", record["user_id"]):
            raise ValueError()
        if not args.backup.is_file():
            raise ValueError()
        with closing(sqlite3.connect(args.backup.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError()
            rows = db.execute("SELECT "+",".join(FIELDS)+" FROM memories "
                              "WHERE owner_id='default' AND scope='private' ORDER BY id").fetchall()
            kv = db.execute("SELECT key,value_json FROM kv_store WHERE namespace='user:default'").fetchall()
            memories = [dict(r) for r in rows if not SECRET.search(r["key"]+" "+r["value"])]
            prefs = {r["key"]:json.loads(r["value_json"]) for r in kv
                     if not SECRET.search(r["key"]+" "+r["value_json"])}
        print("Recuerdos privados seleccionados:",len(memories))
        print("Preferencias privadas seleccionadas:",len(prefs))
        print("Omitidos por posible credencial:",len(rows)+len(kv)-len(memories)-len(prefs))
        if not args.apply:
            print("Solo inventario. No se envió información.")
            return 0
        headers = {"Authorization":"Bearer "+record["token"]}
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            account = client.get(ORIGIN+"/device/me",headers=headers)
            account.raise_for_status()
            if account.json()["user_id"] != record["user_id"]:
                raise ValueError()
            print("Cuenta destino:",account.json()["email"])
            response = client.post(ORIGIN+"/device/memory/import",headers=headers,
                                   json={"expected_user_id":record["user_id"],"memories":memories,"preferences":prefs})
            response.raise_for_status()
            result = response.json()
            if result["user_id"] != record["user_id"]:
                raise ValueError()
            for field in ("backup_id","memories_added","memories_existing","preferences_added","preferences_existing"):
                print(field+":",result[field])
        return 0
    except httpx.HTTPStatusError as exc:
        print("Servidor HTTP",exc.response.status_code)
    except Exception:
        print("No se pudo completar. No se mostrarán datos privados ni credenciales.")
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
