"""Perfiles familiares: identidad, permisos y preferencias.

Cada usuario tiene:
- user_id único y display_name.
- is_minor: activa permisos restringidos (Fase 4 los aplicará).
- permissions: "standard" | "restricted" | "admin".
- voice_prefs: JSON libre para configuración de voz (Fase 3).

La memoria de cada usuario está aislada por user_id en el repositorio;
la memoria compartida usa el namespace "shared:home".
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from backend.memory.database import Database

PERMISSION_LEVELS = ("restricted", "standard", "admin")


@dataclass(frozen=True)
class UserProfile:
    user_id: str
    display_name: str
    is_minor: bool
    permissions: str
    voice_prefs: dict


class ProfileStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        user_id: str,
        display_name: str,
        *,
        is_minor: bool = False,
        permissions: str = "standard",
    ) -> UserProfile:
        if permissions not in PERMISSION_LEVELS:
            raise ValueError(f"permissions inválido: {permissions}")
        if is_minor and permissions == "admin":
            raise ValueError("un menor no puede tener permisos admin")
        self._db.execute(
            """INSERT INTO profiles
               (user_id, display_name, is_minor, permissions)
               VALUES (?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET
                 display_name=excluded.display_name,
                 is_minor=excluded.is_minor,
                 permissions=excluded.permissions""",
            (user_id, display_name, int(is_minor), permissions),
        )
        return self.get(user_id)  # type: ignore[return-value]

    def get(self, user_id: str) -> UserProfile | None:
        row = self._db.query_one(
            "SELECT * FROM profiles WHERE user_id=?", (user_id,)
        )
        if row is None:
            return None
        return UserProfile(
            user_id=row["user_id"],
            display_name=row["display_name"],
            is_minor=bool(row["is_minor"]),
            permissions=row["permissions"],
            voice_prefs=json.loads(row["voice_prefs"] or "{}"),
        )

    def ensure(self, user_id: str, display_name: str | None = None) -> UserProfile:
        """Devuelve el perfil o lo crea con valores por defecto."""
        profile = self.get(user_id)
        if profile:
            return profile
        return self.create(user_id, display_name or user_id)

    def update_voice_prefs(self, user_id: str, updates: dict) -> UserProfile | None:
        """Actualiza preferencias/vínculos de voz sin reemplazar el perfil."""
        with self._db.transaction():
            profile = self.get(user_id)
            if profile is None:
                return None
            prefs = dict(profile.voice_prefs)
            prefs.update(updates)
            self._db.execute(
                "UPDATE profiles SET voice_prefs=? WHERE user_id=?",
                (json.dumps(prefs, ensure_ascii=False), user_id),
            )
        return self.get(user_id)

    def list(self) -> list[UserProfile]:
        rows = self._db.query("SELECT * FROM profiles ORDER BY user_id")
        return [
            UserProfile(
                user_id=r["user_id"],
                display_name=r["display_name"],
                is_minor=bool(r["is_minor"]),
                permissions=r["permissions"],
                voice_prefs=json.loads(r["voice_prefs"] or "{}"),
            )
            for r in rows
        ]

    def delete(self, user_id: str) -> bool:
        """Elimina un perfil y sus datos privados en una sola operación.

        La memoria compartida del hogar no se elimina al borrar un perfil.
        Los eventos de auditoría privados se eliminan junto con sus datos
        para evitar que un perfil recreado herede el historial anterior.
        """
        try:
            with self._db.transaction():
                if self.get(user_id) is None:
                    return False
                self._db.execute("DELETE FROM messages WHERE user_id=?", (user_id,))
                self._db.execute(
                    "DELETE FROM kv_store WHERE namespace=?",
                    (f"user:{user_id}",),
                )
                self._db.execute(
                    "DELETE FROM memories WHERE owner_id=? AND scope='private'",
                    (user_id,),
                )
                self._db.execute(
                    "DELETE FROM memory_events WHERE owner_id=?",
                    (user_id,),
                )
                self._db.execute(
                    "DELETE FROM commitments WHERE owner_id=?",
                    (user_id,),
                )
                self._db.execute(
                    "DELETE FROM agent_tasks WHERE user_id=?",
                    (user_id,),
                )
                cur = self._db.execute(
                    "DELETE FROM profiles WHERE user_id=?", (user_id,)
                )
                return cur.rowcount > 0
        except sqlite3.Error:
            return False
