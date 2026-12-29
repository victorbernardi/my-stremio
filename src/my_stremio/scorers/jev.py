"""Scorer via Jev — pela Command Code (padrão) ou direto na TypeSafe.

Command Code: https://commandcode.ai/docs/provider#decision-models-typesafe-jev
TypeSafe:     https://docs.typesafe.ai/api/system-one

Uma chamada por candidato (padrão do cookbook de re-ranking), em paralelo:
  state     = perfil de gosto + ficha do título
  questions = gostaria (noul 0–1, usado como P(gostar)) + motivo (choice)
"""
from concurrent.futures import ThreadPoolExecutor
import time

import httpx

from .base import Score

PROVIDERS = {
    "commandcode": ("https://api.commandcode.ai/provider/v1/systemone", "typesafe/jev"),
    "typesafe": ("https://api.typesafe.ai/v1/systemone", "jev-latest"),
}

REASONS = {
    "genero": "O gênero é o que mais combina (ou destoa) do gosto",
    "diretor": "Diretor/criador ou estilo de direção",
    "tom": "Tom, clima e ritmo da obra",
    "elenco": "Atores e atrizes",
    "tema": "Tema, assunto ou premissa",
    "outro": "Nenhum dos anteriores",
}

QUESTIONS = {
    "gostaria": {
        "type": "noul",
        "instructions": (
            "Verdadeiro se, pelo perfil de gosto, esta pessoa provavelmente gostaria do título candidato. "
            "Títulos parecidos com os que ela AMA contam a favor; parecidos com os que ODEIA ou ABANDONOU contam contra. "
            "As PREFERÊNCIAS DECLARADAS, quando existirem, pesam mais que o histórico: "
            "candidato que viola uma preferência declarada (ex.: desenho/anime) é falso, "
            "e candidato no tema declarado como amado conta forte a favor."
        ),
    },
    "motivo": {
        "type": "choice",
        "instructions": "Qual fator do título mais pesa nessa avaliação para esta pessoa",
        "criteria": REASONS,
    },
}


class JevScorer:
    def __init__(self, api_key: str | None, provider: str = "commandcode", workers: int = 12):
        if not api_key:
            raise RuntimeError("Chave do Jev ausente (COMMAND_CODE_API_KEY ou TYPESAFE_API_KEY).")
        self.client = httpx.Client(
            headers={"Authorization": f"Bearer {api_key}"}, timeout=30
        )
        self.workers = workers
        self.url, self.model = self._detect(provider)

    def _detect(self, preferred: str) -> tuple[str, str]:
        """Testa o provedor preferido e depois o outro; fica com o que aceitar a chave."""
        order = [preferred] + [p for p in PROVIDERS if p != preferred]
        probe = {"state": "teste", "questions": {"ok": {"type": "noul", "instructions": "Isto é um teste"}}}
        for name in order:
            url, model = PROVIDERS[name]
            r = self.client.post(url, json={**probe, "model": model})
            if r.status_code not in (401, 403):
                print(f"Jev: provedor {name} ({r.status_code})")
                return url, model
        raise RuntimeError("A chave do Jev não foi aceita pela Command Code nem pela TypeSafe.")

    def _one(self, profile: str, c: dict) -> Score | None:
        state = {
            "perfil_de_gosto": profile,
            "candidato": {
                "titulo": c["title"],
                "ano": c.get("year", ""),
                "generos": c.get("genres", []),
                "sinopse": c.get("overview", "")[:600],
                "nota_publico": c.get("vote_average"),
                "votos": c.get("vote_count"),
            },
        }
        body = {"model": self.model, "state": state, "questions": QUESTIONS}
        for attempt in range(4):
            r = self.client.post(self.url, json=body)
            if r.status_code in (429, 529, 500, 502, 503):
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            a = r.json()["answers"]
            return Score(tmdb_id=c["tmdb_id"], p_like=a["gostaria"]["noul"], reason=a["motivo"]["choice"])
        return None

    def score(self, profile: str, candidates: list[dict]) -> list[Score]:
        with ThreadPoolExecutor(self.workers) as ex:
            results = list(ex.map(lambda c: self._one(profile, c), candidates))
        return [s for s in results if s]
