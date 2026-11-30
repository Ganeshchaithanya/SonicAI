"""Role-scoped retrieval of complete questions. The index holds examples, never project answers."""

import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from math import sqrt
from pathlib import Path
from unicodedata import category, normalize

from .voice_routing import CHANGE_REQUEST
from .local_speech import decoder_lock, release_decoder

logger = logging.getLogger(__name__)
BANK_PATH = Path(__file__).with_name("question_bank.tsv")
all_roles = frozenset(("worker", "contractor", "engineer"))
supervisors = all_roles - {"worker"}
worker = frozenset(("worker",))
contractor = frozenset(("contractor",))

# The route identifies a fixed backend resolver. The model never selects database fields or URLs.
ROLE_ACCESS = {
    "attendance": worker, "work": all_roles, "break": worker, "meal": worker, "overtime": worker,
    "budget": supervisors, "committed": supervisors, "crew": supervisors,
    "equipment_hold": all_roles, "equipment_ready": all_roles, "approvals": supervisors,
    "progress": supervisors, "reports": supervisors, "supplier_food": contractor,
    "supplier_items": contractor, "regular_pay": contractor, "overtime_pay": contractor,
    "documents": supervisors, "deliveries": contractor, "materials": contractor,
    "lunch_cost": contractor, "medical_cost": contractor, "location": worker,
    "profile": all_roles, "history": all_roles, "staffing": all_roles - {"engineer"},
    "shift_time": worker, "project": all_roles,
    "planning_detail": supervisors, "report_detail": supervisors, "budget_total": supervisors,
    "equipment_cost": contractor, "calendar": all_roles - {"engineer"}, "unrecognized": all_roles,
}

EXPLICIT_COMMAND = re.compile(
    r"^(?:open|go to|switch to|leave|start|end|confirm|cancel|search|check out)\b|"
    r"^(?:show (?:the )?)?(?:sos|first aid)\b",
)
REQUEST_CUE = re.compile(r"\b(?:am|are|can|could|did|do|does|has|have|how|is|tell|what|when|where|which|who|why|would)\b")
CONJUNCTION = re.compile(r"\b(?:and|also|as well as)\b|और|ಮತ್ತು|மற்றும்|మరియు")
LOCAL_QUESTION_CUE = re.compile(r"क्या|कौन|कितन|कहाँ|क्यों|ಎಷ್ಟು|ಏನು|ಯಾವ|ಎಲ್ಲಿ|ಏಕೆ|ಯೇ\s*$|என்ன|எவ்வளவு|எந்த|எங்கே|ஏன்|தா\s*$|ఎంత|ఏమి|ఏది|ఎక్కడ|ఎందుకు|ందా\s*$")
# These distinctions break ties between already plausible full-sentence matches.
CONTEXT_HINTS = {
    "reports": re.compile(r"\bpdf\b.*\b(?:ready|available|processed|yet)\b|\b(?:have|download)\b.*\bpdf\b"),
    "attendance": re.compile(r"வந்த.*பதிவு|హాజరు.*(?:కనిపి|నమోదై)"),
    "meal": re.compile(r"(?:சாப்பாடு|உணவு).*(?:என்ன|கிடைக்)|తినడానికి.*(?:ఏమి|ఇస్తారు)"),
    "budget": re.compile(r"(?:నిధి|బడ్జెట్|డబ్బు).*మిగిలి"),
}


@dataclass(frozen=True)
class Example:
    route: str
    locale: str
    question: str
    normalized: str


@dataclass(frozen=True)
class QuestionMatch:
    route: str | None = None
    references: tuple[tuple[str, str], ...] = ()


def normalize_question(text):
    return " ".join("".join(ch if category(ch)[0] in "LMN" else " "
                            for ch in normalize("NFKC", text).casefold()
                            if ch not in "\u200c\u200d").split())


@lru_cache(maxsize=1)
def examples():
    answer = []
    seen = set()
    for row in BANK_PATH.read_text(encoding="utf-8-sig").splitlines():
        if not row or row.startswith("#"):
            continue
        route, locale, questions = row.split("|", 2)
        if route not in ROLE_ACCESS:
            raise ValueError(f"Unknown question resolver {route}")
        for question in questions.split("\t"):
            value = normalize_question(question)
            if not value or value in seen:
                raise ValueError(f"Duplicate or empty question: {question}")
            seen.add(value)
            answer.append(Example(route, locale, question, value))
    return tuple(answer)


def might_be_question(raw):
    return bool("?" in raw or "？" in raw or REQUEST_CUE.search(raw.casefold()) or
                LOCAL_QUESTION_CUE.search(raw.rstrip(".!।")))


def question_allowed(raw, normalized):
    if not might_be_question(raw) or EXPLICIT_COMMAND.search(normalized):
        return False
    # A read-only question can mention approvals or recorded costs. Block mutation verbs
    # only when they introduce the utterance, or follow a new coordinated command.
    if CHANGE_REQUEST.match(normalized):
        return False
    if re.match(r"^(?:please |can you |could you |would you )+(?:approve|reject|record|delete|create|update|cancel|mark|start|stop|set|submit)\b",
                normalized):
        return False
    return True


def sentence_features(value):
    tokens = value.split()
    chars = f" {value} "
    features = Counter({("word", token): 2 for token in tokens})
    features.update(("pair", left, right) for left, right in zip(tokens, tokens[1:]))
    features.update(("char", chars[i:i + 3]) for i in range(len(chars) - 2))
    return features


@lru_cache(maxsize=1)
def fallback_index():
    return [(item, sentence_features(item.normalized)) for item in examples()]


def lexical_scores(value):
    query = sentence_features(value)
    norm = sqrt(sum(n*n for n in query.values()))
    for item, features in fallback_index():
        target_norm = sqrt(sum(n*n for n in features.values()))
        score = sum(n * features.get(key, 0) for key, n in query.items()) / (norm * target_norm)
        yield item, score


@lru_cache(maxsize=1)
def encoder(folder):
    import onnxruntime as ort
    from sentencepiece import SentencePieceProcessor

    ort.disable_telemetry_events()
    tokenizer = SentencePieceProcessor(model_file=str(folder / "sentencepiece.bpe.model"))
    config = ort.SessionOptions()
    config.intra_op_num_threads = 2
    config.inter_op_num_threads = 1
    config.enable_cpu_mem_arena = False
    config.enable_mem_pattern = False
    config.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    config.add_session_config_entry("session.disable_prepacking", "1")
    session = ort.InferenceSession(str(folder / "model.onnx"), sess_options=config, providers=["CPUExecutionProvider"])
    return tokenizer, session


def vectors(folder, phrases):
    import numpy as np

    tokenizer, session = encoder(folder)
    ids, mask = encode_questions(tokenizer, phrases)
    inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
    hidden = session.run(None, {field.name: inputs[field.name] for field in session.get_inputs()})[0]
    pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1)[:, None]
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def encode_questions(tokenizer, phrases):
    import numpy as np

    batch = tokenizer.encode(["query: " + phrase for phrase in phrases])
    # XLM-R reserves four special IDs. Normal SentencePiece IDs are shifted by one.
    batch = [[0, *(3 if token == tokenizer.unk_id() else token + 1 for token in tokens[:126]), 2]
             for tokens in batch]
    width = max(map(len, batch))
    ids = np.asarray([tokens + [1] * (width - len(tokens)) for tokens in batch], dtype=np.int64)
    return ids, (ids != 1).astype(np.int64)


@lru_cache(maxsize=1)
def semantic_index(folder):
    import numpy as np

    path = index_file(folder)
    if path.is_file():
        return np.load(path, allow_pickle=False)
    questions = [item.question for item in examples()]
    return np.concatenate([vectors(folder, questions[start:start + 12])
                           for start in range(0, len(questions), 12)]).astype(np.float32)


def index_file(folder):
    # A changed catalog invalidates vectors packaged in an older build.
    digest = sha256(BANK_PATH.read_bytes()).hexdigest()[:12]
    return folder / f"questions-{digest}.npy"


def semantic_scores(raw):
    configured = os.getenv("SONIC_QUESTION_MODEL")
    if not configured or not decoder_lock.acquire(timeout=2):
        return None
    try:
        folder = Path(configured)
        release_decoder()
        distances = semantic_index(folder) @ vectors(folder, [raw])[0]
        return [(item, float(score)) for item, score in zip(examples(), distances, strict=True)]
    except (ImportError, RuntimeError, OSError, ValueError, TypeError) as error:
        logger.warning("Sentence model unavailable (%s). Using question examples.", type(error).__name__)
        return None
    finally:
        decoder_lock.release()


def best_route(scores, threshold, margin):
    best = {}
    for item, score in scores:
        best[item.route] = max(score, best.get(item.route, 0))
    ranked = sorted(best, key=best.get, reverse=True)
    if len(ranked) < 2:
        return None
    first, second = ranked[:2]
    if best[first] >= threshold and best[first] - best[second] >= margin:
        return first
    return None


def match_question(raw, role):
    normalized = normalize_question(raw)
    if not normalized:
        return QuestionMatch()
    exact = next((item.route for item in examples() if item.normalized == normalized), None)
    if exact:
        return QuestionMatch(visible_route(exact, role))
    if not question_allowed(raw, normalized):
        return QuestionMatch()
    clauses = [part.strip() for part in CONJUNCTION.split(raw, maxsplit=2) if part.strip()]
    if len(clauses) > 1 and sum(might_be_question(part) for part in clauses) > 1:
        return QuestionMatch("clarify")
    if len(normalized.split()) > 42:
        return QuestionMatch("clarify")
    lexical = best_route(lexical_scores(normalized), .66, .09)
    if lexical:
        return QuestionMatch(visible_route(lexical, role))
    dense = semantic_scores(raw)
    if dense:
        supported = {route for route, pattern in CONTEXT_HINTS.items() if pattern.search(normalized)}
        if len(supported) == 1:
            dense = [(item, score + .04 if item.route in supported and score >= .86 else score)
                     for item, score in dense]
    route = best_route(dense, .81, .033) if dense else None
    if route:
        return QuestionMatch(visible_route(route, role))
    if not dense:
        return QuestionMatch()
    reference_routes = {}
    for item, score in sorted(dense, key=lambda pair: pair[1], reverse=True):
        if score >= .81 and item.route != "unrecognized" and role in ROLE_ACCESS[item.route]:
            reference_routes.setdefault(item.route, item.question)
    return QuestionMatch(references=tuple(reference_routes.items())[:4])


def visible_route(route, role):
    if route == "unrecognized":
        return "unknown"
    return route if role in ROLE_ACCESS[route] else "unavailable"


if __name__ == "__main__":
    import numpy as np

    location = Path(os.environ["SONIC_QUESTION_MODEL"])
    np.save(index_file(location), semantic_index(location), allow_pickle=False)
