from __future__ import annotations

import json
import re
import time
from typing import Any, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel

from app.config import (
    get_configured_llm_targets,
    get_gemini_api_key,
    get_gemini_model,
)

T = TypeVar("T", bound=BaseModel)


class LLMNotConfiguredError(RuntimeError):
    """Se lanza cuando ningún proveedor LLM está configurado en back/.env."""


def _extract_json_block(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if match:
            return match.group(1).strip()
    return text


def _build_json_schema_instruction(system_instruction: str, response_schema: Type[BaseModel]) -> str:
    schema_json = json.dumps(response_schema.model_json_schema(), ensure_ascii=False)
    return (
        f"{system_instruction}\n\n"
        "FORMATO DE SALIDA OBLIGATORIO: Devuelve ÚNICAMENTE un objeto JSON válido (sin markdown, sin ```json) "
        f"que cumpla exactamente este JSON Schema:\n{schema_json}"
    )


def _fit_prompt_for_local_model(user_prompt: str, max_chars: int = 18_000) -> str:
    """Ajusta el prompt para un modelo local conservando todas las fuentes de forma balanceada por líneas."""
    if len(user_prompt) <= max_chars:
        return user_prompt

    marker = "\n\n=== FUENTE "
    parts = user_prompt.split(marker)
    if len(parts) <= 1:
        return user_prompt[:max_chars]

    preamble = parts[0]
    blocks = parts[1:]
    # Preservar el bloque de instrucciones finales si venían pegadas al último bloque
    footer = ""
    footer_sep = "\n\nINSTRUCCIONES PARA RESPUESTA"
    if footer_sep in blocks[-1]:
        last_body, _, tail = blocks[-1].partition(footer_sep)
        blocks[-1] = last_body
        footer = footer_sep + tail

    reserved = len(preamble) + len(footer) + 220
    available = max(3_000, max_chars - reserved)
    per_source_budget = max(900, available // max(1, len(blocks)))

    trimmed_blocks: list[str] = []
    for block in blocks:
        full_block = marker + block
        if len(full_block) <= per_source_budget:
            trimmed_blocks.append(full_block)
            continue
        cut = full_block[: per_source_budget - 60]
        last_nl = cut.rfind("\n")
        if last_nl > 120:
            cut = cut[:last_nl]
        trimmed_blocks.append(cut + "\n[... líneas restantes omitidas por límite de contexto local ...]")

    return (
        preamble
        + "".join(trimmed_blocks)
        + footer
        + "\n\n[Nota del sistema: cada fuente se recortó de forma equilibrada para conservar todas las etapas en el modelo local.]"
    )


class MultiProviderLLMClient:
    """
    Cliente LLM multiproveedor con failover automático ante errores de cuota (429),
    saturación (503), modelo no disponible (404), timeout o fallos de conexión.

    Soporta: Gemini, OpenRouter, OpenAI, Groq y Ollama local (ilimitado en tu GPU).
    """

    def __init__(
        self,
        targets: Optional[list[dict[str, str]]] = None,
        timeout_seconds: float = 35.0,
    ):
        self.targets = targets if targets is not None else get_configured_llm_targets()
        self.timeout_seconds = timeout_seconds
        self.last_used_provider: str = self.targets[0]["provider"] if self.targets else "none"
        self.last_used_model: str = self.targets[0]["model"] if self.targets else get_gemini_model()
        self.fallback_events: list[str] = []
        self._cooldown_until: dict[str, float] = {}

    @property
    def is_configured(self) -> bool:
        return len(self.targets) > 0

    @property
    def default_model(self) -> str:
        return self.last_used_model

    def _call_gemini(
        self,
        *,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        temperature: float,
    ) -> T:
        from google import genai
        from google.genai import types

        # Si hay respaldos configurados, acotar timeout y reintentos para acelerar el failover
        has_fallbacks = len(self.targets) > 1
        retry_attempts = 1 if has_fallbacks else 2
        effective_timeout = min(self.timeout_seconds, 25.0) if has_fallbacks else self.timeout_seconds
        http_options = types.HttpOptions(
            timeout=int(effective_timeout * 1000),
            retry_options=types.HttpRetryOptions(attempts=retry_attempts, initial_delay=1.0, max_delay=2.5),
        )
        client = genai.Client(api_key=get_gemini_api_key(), http_options=http_options)

        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "response_mime_type": "application/json",
            "response_schema": response_schema,
        }
        if hasattr(types, "ThinkingConfig") and hasattr(types, "ThinkingLevel"):
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW
            )

        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )

        if response.parsed is not None and isinstance(response.parsed, response_schema):
            return response.parsed

        raw_text = _extract_json_block(response.text or "")
        if not raw_text:
            raise RuntimeError("Gemini devolvió una respuesta vacía.")
        return response_schema.model_validate_json(raw_text)

    def _call_openai_compatible(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        temperature: float,
    ) -> T:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "http://localhost:5173"
            headers["X-Title"] = "LawInspector"

        full_system = _build_json_schema_instruction(system_instruction, response_schema)
        payload = {
            "model": model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": full_system},
                {"role": "user", "content": user_prompt},
            ],
        }

        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        raw_json = _extract_json_block(content or "")
        if not raw_json:
            raise RuntimeError(f"{provider}/{model} devolvió contenido vacío.")
        return response_schema.model_validate_json(raw_json)

    def _call_ollama(
        self,
        *,
        base_url: str,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        temperature: float,
    ) -> T:
        url = f"{base_url.rstrip('/')}/api/chat"
        full_system = _build_json_schema_instruction(system_instruction, response_schema)
        fitted_prompt = _fit_prompt_for_local_model(user_prompt, max_chars=14_000)
        payload = {
            "model": model,
            "stream": False,
            "think": False,
            "keep_alive": "15m",
            "format": response_schema.model_json_schema(),
            "options": {"temperature": temperature, "num_ctx": 16384, "num_predict": 1400},
            "messages": [
                {"role": "system", "content": full_system},
                {"role": "user", "content": fitted_prompt},
            ],
        }

        # El primer arranque en frío en GPU (carga + warmup + prefill) puede superar 90-120s;
        # darle holgura suficiente en lectura y fallar rápido si Ollama no está escuchando (connect=10s).
        ollama_timeout = httpx.Timeout(
            connect=10.0,
            read=max(self.timeout_seconds, 210.0),
            write=30.0,
            pool=10.0,
        )
        with httpx.Client(timeout=ollama_timeout) as client:
            resp = client.post(url, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()

        content = (data.get("message") or {}).get("content") or ""
        raw_json = _extract_json_block(content)
        if not raw_json:
            raise RuntimeError(f"Ollama ({model}) devolvió contenido vacío.")
        return response_schema.model_validate_json(raw_json)

    def _call_target(
        self,
        target: dict[str, str],
        *,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        temperature: float,
    ) -> T:
        provider = target["provider"]
        model = target["model"]
        if provider == "gemini":
            return self._call_gemini(
                model=model,
                system_instruction=system_instruction,
                user_prompt=user_prompt,
                response_schema=response_schema,
                temperature=temperature,
            )
        if provider == "ollama":
            return self._call_ollama(
                base_url=target.get("base_url", "http://127.0.0.1:11434"),
                model=model,
                system_instruction=system_instruction,
                user_prompt=user_prompt,
                response_schema=response_schema,
                temperature=temperature,
            )
        return self._call_openai_compatible(
            provider=provider,
            base_url=target["base_url"],
            api_key=target["api_key"],
            model=model,
            system_instruction=system_instruction,
            user_prompt=user_prompt,
            response_schema=response_schema,
            temperature=temperature,
        )

    def generate_structured(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        model: str | None = None,
        preferred_provider: str | None = None,
        temperature: float = 0.0,
    ) -> T:
        if not self.targets:
            raise LLMNotConfiguredError(
                "No hay ningún proveedor LLM configurado. Agrega GEMINI_API_KEY, OPENROUTER_API_KEY, "
                "OPENAI_API_KEY, GROQ_API_KEY o activa OLLAMA_ENABLED=true en back/.env."
            )

        candidates = list(self.targets)
        if preferred_provider and preferred_provider != "auto":
            preferred = [t for t in candidates if t["provider"] == preferred_provider]
            others = [t for t in candidates if t["provider"] != preferred_provider]
            candidates = preferred + others

        if model:
            # Si se pidió un modelo específico de Gemini (p.ej. verificador), priorizarlo
            matching = [t for t in candidates if t["model"] == model]
            rest = [t for t in candidates if t["model"] != model]
            if matching:
                candidates = matching + rest

        # Respetar enfriamiento temporal (ej. 429 RPM o 503 puntual) posponiendo temporalmente objetivos en pausa
        now_mono = time.monotonic()
        ready = [t for t in candidates if self._cooldown_until.get(f"{t['provider']}/{t['model']}", 0.0) <= now_mono]
        cooling = [t for t in candidates if self._cooldown_until.get(f"{t['provider']}/{t['model']}", 0.0) > now_mono]
        candidates = ready + cooling

        errors: list[str] = []
        for idx, target in enumerate(candidates):
            label = f"{target['provider']}/{target['model']}"
            t0 = time.perf_counter()
            print(f"[LawInspector] Intentando LLM ({idx + 1}/{len(candidates)}): {label}...", flush=True)
            try:
                parsed = self._call_target(
                    target,
                    system_instruction=system_instruction,
                    user_prompt=user_prompt,
                    response_schema=response_schema,
                    temperature=temperature,
                )
                elapsed = time.perf_counter() - t0
                self.last_used_provider = target["provider"]
                self.last_used_model = target["model"]
                self._cooldown_until.pop(label, None)
                print(f"[LawInspector] {label} respondió en {elapsed:.1f}s.", flush=True)
                return parsed
            except Exception as exc:
                err_str = str(exc)
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    self._cooldown_until[label] = time.monotonic() + 65.0
                elif "503" in err_str or "504" in err_str or "UNAVAILABLE" in err_str or "DEADLINE_EXCEEDED" in err_str:
                    self._cooldown_until[label] = time.monotonic() + 120.0
                short_err = f"{label}: {type(exc).__name__} ({err_str[:140]})"
                errors.append(short_err)
                self.fallback_events.append(short_err)
                print(f"[LawInspector] Falló {short_err} → probando siguiente respaldo...", flush=True)

        raise RuntimeError(
            "Todos los proveedores/modelos configurados fallaron: " + " | ".join(errors)
        )


# Alias de compatibilidad hacia atrás
GeminiStructuredClient = MultiProviderLLMClient
