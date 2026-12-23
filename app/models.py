"""The three local models. Each is a small class, so any of them can be swapped."""

import threading

import httpx

from .config import Settings
from .errors import UserError


class Embedder:
    """Multilingual embeddings: an Urdu question lands near an English passage."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._model = None
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self._settings.embedding_model, device=self._settings.model_device)
            return self._model.encode(texts, batch_size=8, normalize_embeddings=True).tolist()


class Reranker:
    """Reads the question and a passage together; slower but more precise than vectors."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._model = None
        self._lock = threading.Lock()

    def score(self, question: str, texts: list[str]) -> list[float]:
        with self._lock:
            if self._model is None:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(
                    self._settings.reranker_model, device=self._settings.model_device, max_length=1024
                )
            return [float(s) for s in self._model.predict([(question, text) for text in texts], batch_size=8)]


class PromptTooLong(UserError):
    def __init__(self):
        super().__init__("The text is too long for the language model. Raise LAZY_CONTEXT_TOKENS, or select less.", 422)


class ReplyCutOff(UserError):
    """The reply reached its length limit. `text` is the part that was written."""

    def __init__(self, text: str):
        super().__init__("The language model's reply was too long and was cut off.", 503)
        self.text = text


class OllamaLLM:
    def __init__(self, settings: Settings, model: str = ""):
        self._settings = settings
        self._model = model or settings.llm_model

    def chat(self, system: str, user: str, schema: dict | None = None, max_tokens: int = 1200) -> str:
        """With a schema the reply is JSON. Raises instead of ever dropping part of a prompt or reply."""
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,
            # By default Ollama silently cuts prompts longer than num_ctx. Refuse them instead.
            "truncate": False,
            "shift": False,
            "options": {"temperature": 0, "num_ctx": self._settings.context_tokens, "num_predict": max_tokens},
        }
        if schema:
            body["format"] = schema
        try:
            response = httpx.post(f"{self._settings.ollama_url}/api/chat", json=body, timeout=1800)
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise UserError(f"The model {self._model} is not installed. Run: ollama pull {self._model}", 503)
            if error.response.status_code in (400, 413) and "context" in error.response.text.lower():
                raise PromptTooLong()
            raise UserError(f"The language model failed: {error.response.text[:200]}", 503)
        except httpx.TimeoutException:
            raise UserError("The language model took too long to answer. Try a smaller model.", 503)
        except httpx.HTTPError:
            raise UserError("The language model is not reachable. Check that Ollama is running.", 503)
        reply = response.json()
        text = reply["message"]["content"].strip()
        if reply.get("done_reason") == "length":
            raise ReplyCutOff(text)
        return text
