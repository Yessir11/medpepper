"""Pont vers le gateway Hermes : WebSocket JSON-RPC d'un côté, texte de l'autre.

Le gateway n'écoute qu'en local et demande un ticket à usage unique (30 s). On
prend ce ticket une fois, puis on garde la connexion ouverte : un tour de parole
ne paie ni le ticket (~1,5 à 3 s), ni le démarrage d'un process.

Sécurité : l'API est joignable sans authentification depuis le réseau, donc
l'agent exposé ne doit disposer d'AUCUN outil. Deux verrous indépendants :

* le profil Hermes dédié (``pepper``), dont la liste d'outils est vide. Le ticket
  est lié à ce profil et ne permet pas d'ouvrir une session du profil principal ;
* ``toolsets=[]`` demandé à la création de chaque session.

Création du profil : voir hermes/NOTICE-EXPOSITION-HTTP.md.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import uuid

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from websockets.protocol import State

PROFIL = os.environ.get("HERMES_PROFIL", "pepper")
TIMEOUT_TOUR = float(os.environ.get("HERMES_TIMEOUT_GATEWAY", "15"))
TIMEOUT_RPC = 10.0
TIMEOUT_TICKET = 20.0


class GatewayIndisponible(RuntimeError):
    """Gateway arrêté, profil absent, refus ou délai dépassé."""


class PontGateway:
    def __init__(self) -> None:
        self._ws = None
        self._lecteur: asyncio.Task | None = None
        self._connexion = asyncio.Lock()
        self._numero = 0
        self._attentes: dict[int, asyncio.Future] = {}
        # session de l'API -> session du gateway
        self._sessions: dict[str, str] = {}
        self._verrous: dict[str, asyncio.Lock] = {}
        # session du gateway -> fins de tour reçues
        self._fins: dict[str, asyncio.Queue] = {}

    @property
    def connecte(self) -> bool:
        return self._ws is not None and self._ws.state is State.OPEN

    # -- connexion ----------------------------------------------------------

    async def _ticket(self) -> dict:
        binaire = shutil.which("hermes") or os.path.expanduser("~/.local/bin/hermes")
        try:
            process = await asyncio.create_subprocess_exec(
                binaire, "-p", PROFIL, "gateway", "attach",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise GatewayIndisponible("commande hermes introuvable") from exc
        try:
            sortie, _ = await asyncio.wait_for(process.communicate(), TIMEOUT_TICKET)
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise GatewayIndisponible("le gateway n'a pas délivré de ticket") from exc
        try:
            acces = json.loads(sortie)
            acces["url"], acces["protocols"]
        except (ValueError, KeyError, TypeError) as exc:
            raise GatewayIndisponible(
                f"gateway non joignable pour le profil {PROFIL} (hermes gateway status)"
            ) from exc
        return acces

    async def connecter(self) -> None:
        async with self._connexion:
            if self.connecte:
                return
            await self._couper()
            acces = await self._ticket()
            try:
                self._ws = await connect(
                    acces["url"], subprotocols=acces["protocols"], proxy=None,
                    ping_interval=None, open_timeout=10, max_size=8 * 1024 * 1024,
                )
            except (OSError, TimeoutError, WebSocketException) as exc:
                raise GatewayIndisponible(f"connexion au gateway refusée : {exc}") from exc
            self._lecteur = asyncio.create_task(self._lire(self._ws))

    async def _couper(self) -> None:
        if self._lecteur is not None:
            self._lecteur.cancel()
            await asyncio.gather(self._lecteur, return_exceptions=True)
            self._lecteur = None
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
        # Les abonnements meurent avec la connexion, pas les conversations : elles
        # sont reprises (session.resume) à leur prochain tour.
        self._fins.clear()

    async def fermer(self) -> None:
        async with self._connexion:
            await self._couper()

    async def _lire(self, ws) -> None:
        try:
            async for brut in ws:
                trame = json.loads(brut)
                if "method" not in trame:
                    attente = self._attentes.get(trame.get("id"))
                    if attente is not None and not attente.done():
                        attente.set_result(trame)
                    continue
                params = trame.get("params") or {}
                if params.get("type") in ("message.complete", "error"):
                    file = self._fins.get(params.get("session_id"))
                    if file is not None:
                        file.put_nowait(params)
        except (WebSocketException, OSError, ValueError):
            pass
        finally:
            # Réveille tout le monde : personne n'attend une connexion morte.
            for attente in self._attentes.values():
                if not attente.done():
                    attente.set_exception(GatewayIndisponible("connexion au gateway perdue"))
            for file in self._fins.values():
                file.put_nowait(None)

    async def _rpc(self, methode: str, **params) -> dict:
        if not self.connecte:
            raise GatewayIndisponible("gateway déconnecté")
        self._numero += 1
        numero = self._numero
        attente = asyncio.get_running_loop().create_future()
        self._attentes[numero] = attente
        try:
            await self._ws.send(json.dumps(
                {"jsonrpc": "2.0", "id": numero, "method": methode, "params": params}
            ))
            trame = await asyncio.wait_for(attente, TIMEOUT_RPC)
        except TimeoutError as exc:
            raise GatewayIndisponible(f"{methode} : délai dépassé") from exc
        except (WebSocketException, OSError) as exc:
            raise GatewayIndisponible("connexion au gateway perdue") from exc
        finally:
            self._attentes.pop(numero, None)
        if "error" in trame:
            raise GatewayIndisponible(f"{methode} : {trame['error'].get('message', 'refusé')}")
        return trame.get("result") or {}

    # -- dialogue -----------------------------------------------------------

    async def demander(self, texte: str, session_id: str) -> str:
        """Un tour de parole. Les tours d'une même session passent un par un."""
        async with self._verrous.setdefault(session_id, asyncio.Lock()):
            await self.connecter()
            distante = self._sessions.get(session_id)
            if distante is not None and distante not in self._fins:
                try:
                    await self._rpc("session.resume", profile=PROFIL, session_id=distante)
                    self._fins[distante] = asyncio.Queue()
                except GatewayIndisponible:
                    distante = None  # supprimée côté Hermes : on en ouvre une neuve
            if distante is None:
                creee = await self._rpc(
                    "session.create", profile=PROFIL, request_id=uuid.uuid4().hex,
                    source="cli", reasoning="none", toolsets=[],
                )
                distante = creee["session_id"]
                self._fins[distante] = asyncio.Queue()
                self._sessions[session_id] = distante
            file = self._fins[distante]

            recu = await self._rpc(
                "prompt.submit", session_id=distante,
                submission_id=uuid.uuid4().hex, text=texte,
            )
            try:
                async with asyncio.timeout(TIMEOUT_TOUR):
                    while True:
                        fin = await file.get()
                        if fin is None:
                            raise GatewayIndisponible("connexion au gateway perdue")
                        # Ignore la fin tardive d'un tour précédent abandonné.
                        if fin.get("admission_id") in (None, recu.get("admission_id")):
                            break
            except TimeoutError as exc:
                raise GatewayIndisponible("Hermes n'a pas répondu à temps") from exc

            charge = fin.get("payload") or {}
            reponse = charge.get("text")
            if fin.get("type") == "error" or charge.get("status") not in (None, "complete"):
                raise GatewayIndisponible(str(charge.get("error") or "tour en erreur")[:200])
            if not isinstance(reponse, str) or not reponse.strip():
                raise GatewayIndisponible("réponse vide de Hermes")
            return reponse.strip()

    async def oublier(self, session_id: str) -> None:
        """Supprime aussi la conversation de la base locale de Hermes."""
        distante = self._sessions.get(session_id)
        if distante is None:
            return
        async with self._verrous.setdefault(session_id, asyncio.Lock()):
            await self.connecter()
            bilan = await self._rpc("session.prune", ids=[distante])
            if not bilan.get("deleted"):
                raise GatewayIndisponible("session encore occupée")
            self._sessions.pop(session_id, None)
            self._fins.pop(distante, None)
        self._verrous.pop(session_id, None)


pont = PontGateway()
