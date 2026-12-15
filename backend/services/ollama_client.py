
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env")


class OllamaClientError(Exception):
    """Erreur de communication avec Ollama."""
    pass


class OllamaClient:
    """Client HTTP pour communiquer avec un LLM local."""

    def __init__(self):
        self.base_url = os.getenv(
            "OLLAMA_BASE_URL",
            "http://localhost:11434"
        ).rstrip("/")

        self.model = os.getenv(
            "OLLAMA_MODEL",
            "qwen2.5-coder:7b"
        )

        self.timeout = float(
            os.getenv("OLLAMA_TIMEOUT", "600")
        )

        self.temperature = float(
            os.getenv("OLLAMA_TEMPERATURE", "0.0")
        )

        self.num_ctx = int(
            os.getenv("OLLAMA_NUM_CTX", "4096")
        )

        # Durée pendant laquelle le modèle reste chargé en mémoire
        # après une requête (évite de le recharger à chaque question).
        self.keep_alive = os.getenv(
            "OLLAMA_KEEP_ALIVE", "30m"
        )

        # Le premier chargement du modèle (plusieurs Go) peut être long
        # sur un PC sans carte graphique.
        self.load_timeout = float(
            os.getenv("OLLAMA_LOAD_TIMEOUT", "600")
        )

    def health_check(self) -> bool:
        """Vérifie si le serveur Ollama est accessible."""

        try:
            response = httpx.get(
                f"{self.base_url}/api/tags",
                timeout=10
            )

            response.raise_for_status()
            return True

        except httpx.HTTPError:
            return False

    def list_models(self) -> list[str]:
        """Retourne les modèles disponibles localement."""

        try:
            response = httpx.get(
                f"{self.base_url}/api/tags",
                timeout=10
            )

            response.raise_for_status()

            return [
                model["name"]
                for model in response.json().get("models", [])
            ]

        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise OllamaClientError(
                "Impossible de récupérer les modèles Ollama."
            ) from exc

    def warm_up(self) -> None:
        """Charge le modèle en mémoire avant la première question."""

        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "keep_alive": self.keep_alive,
                    # Mêmes réglages que generate(), sinon Ollama
                    # recharge le modèle une deuxième fois.
                    "options": {
                        "num_ctx": self.num_ctx,
                    },
                },
                timeout=self.load_timeout
            )

            response.raise_for_status()

        except httpx.TimeoutException as exc:
            raise OllamaClientError(
                "Le chargement du modèle a pris trop de temps."
            ) from exc

        except httpx.HTTPStatusError as exc:
            raise OllamaClientError(
                "Ollama n'a pas pu charger le modèle "
                f"(erreur {exc.response.status_code}). "
                "Vérifiez la mémoire disponible."
            ) from exc

        except httpx.HTTPError as exc:
            raise OllamaClientError(
                "Impossible de se connecter au serveur Ollama."
            ) from exc

    def generate(
        self,
        prompt: str,
        system: str | None = None
    ) -> str:
        """Génère une réponse à partir d'un prompt."""

        if not prompt.strip():
            raise ValueError("Le prompt ne peut pas être vide.")

        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": self.temperature,
                "num_ctx": self.num_ctx
            }
        }

        if system:
            payload["system"] = system

        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.timeout
            )

            response.raise_for_status()

            data = response.json()
            result = data.get("response")

            if not isinstance(result, str) or not result.strip():
                raise OllamaClientError(
                    "Ollama a retourné une réponse vide ou invalide."
                )

            return result.strip()

        except httpx.TimeoutException as exc:
            raise OllamaClientError(
                "Le délai de génération a été dépassé."
            ) from exc

        except httpx.ConnectError as exc:
            raise OllamaClientError(
                "Impossible de se connecter au serveur Ollama."
            ) from exc

        except httpx.HTTPStatusError as exc:
            raise OllamaClientError(
                f"Erreur HTTP Ollama : {exc.response.status_code}"
            ) from exc

        except httpx.HTTPError as exc:
            raise OllamaClientError(
                "Erreur de communication avec Ollama."
            ) from exc

        except (ValueError, AttributeError) as exc:
            raise OllamaClientError(
                "Réponse JSON Ollama invalide."
            ) from exc
