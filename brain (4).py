"""المخ: بيكلم موديل مجاني (Gemini أو Groq) من غير أي مكتبة خارجية، بـ urllib بس."""
import json
import re

import net

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# لو الموديل الافتراضي اتقفل أو اتغير اسمه، بنجرب اللي بعده
# الأسرع أولاً: flash-lite أسرع من flash بفرق واضح، و8b على Groq أسرع موديل مجاني عندهم
GEMINI_FALLBACKS = ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]
GROQ_FALLBACKS = ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]


class ModelError(Exception):
    pass


def _split(url):
    """يقسم اللينك لدومين ومسار، عشان نستخدم اتصال محفوظ."""
    rest = url.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    return host, "/" + path


def _post(url, payload, headers, timeout=60):
    host, path = _split(url)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": "masaadak/1.0"}
    hdrs.update(headers)
    try:
        _, body, _ = net.post(host, path, data, hdrs, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except net.HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:600]))
    except Exception as e:  # الشبكة قطعت، الدومين محجوب، إلخ
        raise ModelError("شبكة: %s" % e)


def _get(url, timeout=30):
    host, path = _split(url)
    try:
        _, body, _ = net.get(host, path, {"User-Agent": "masaadak/1.0"}, timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except net.HttpError as e:
        raise ModelError("HTTP %s: %s" % (e.status, e.body[:300]))
    except Exception as e:
        raise ModelError("شبكة: %s" % e)


class Model:
    """واجهة واحدة لموديل نصي. provider = gemini أو groq."""

    def __init__(self, provider, api_key, model_name=""):
        self.provider = (provider or "gemini").strip().lower()
        self.api_key = (api_key or "").strip()
        self.model_name = (model_name or "").strip()
        self._tried = []

    # ---- Gemini ----
    def _gemini_candidates(self):
        cands = [self.model_name] if self.model_name else []
        cands += [m for m in GEMINI_FALLBACKS if m not in cands]
        return cands

    def _gemini_list_models(self):
        """يسأل جوجل إيه الموديلات المتاحة فعلاً دلوقتي، بدل ما نفترض."""
        data = _get(GEMINI_URL + "/models?key=" + self.api_key + "&pageSize=100")
        names = []
        for m in data.get("models", []):
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods:
                names.append(m["name"].split("/")[-1])
        return names

    def _gemini_call(self, model, system, messages):
        url = GEMINI_URL + "/models/" + model + ":generateContent?key=" + self.api_key
        contents = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.5, "maxOutputTokens": 900},
        }
        data = _post(url, payload, {"Content-Type": "application/json"})
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من Gemini: " + json.dumps(data)[:400])

    # ---- Groq ----
    def _groq_call(self, model, system, messages):
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "temperature": 0.5,
            "max_tokens": 900,
        }
        data = _post(
            GROQ_URL,
            payload,
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key},
        )
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise ModelError("رد غير متوقع من Groq: " + json.dumps(data)[:400])

    # ---- الواجهة ----
    def reply(self, system, messages):
        errors = []
        if self.provider == "groq":
            for model in ([self.model_name] if self.model_name else []) + [
                m for m in GROQ_FALLBACKS if m != self.model_name
            ]:
                try:
                    return self._groq_call(model, system, messages)
                except ModelError as e:
                    errors.append("%s: %s" % (model, e))
            raise ModelError(" | ".join(errors))

        # Gemini
        for model in self._gemini_candidates():
            try:
                return self._gemini_call(model, system, messages)
            except ModelError as e:
                errors.append("%s: %s" % (model, e))
                if "404" not in str(e):
                    break  # مفتاح غلط أو حصة خلصت: مفيش فايدة من تجربة اسم تاني
        # آخر محاولة: نجيب قايمة الموديلات المتاحة ونجرب أول واحد
        try:
            available = self._gemini_list_models()
            pick = next(
                (m for m in available if "flash" in m and "preview" not in m and "thinking" not in m),
                available[0] if available else None,
            )
            if pick:
                return self._gemini_call(pick, system, messages)
        except ModelError as e:
            errors.append("list-models: %s" % e)
        raise ModelError(" | ".join(errors))


def extract_json_block(text):
    """بيطلّع أول كائن JSON من رد الموديل، حتى لو حاطه بين ``` أو كلام حواليه."""
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    for candidate in (cleaned, text):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start : i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        break
        start = text.find("{", start + 1)
    return None
