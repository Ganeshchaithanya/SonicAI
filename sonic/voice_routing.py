"""Small, keyless concept embeddings for common project questions."""

import math
import re


CONCEPTS = {
    "budget": ("budget", "funds", "funding", "money", "project cost", "बजट", "रकम", "ಬಜೆಟ್", "ಹಣ",
               "பட்ஜெட்", "வரவுசெலவு", "బడ్జెట్", "డబ్బు"),
    "remaining": ("left", "remaining", "balance", "available", "बाकी", "बचा", "शेष", "ಉಳಿದಿದೆ", "ಉಳಿಕೆ",
                  "மீதம்", "மீதமுள்ளது", "మిగిలింది", "మిగులు"),
    "work": ("work", "task", "tasks", "assignment", "assignments", "shift plan", "काम", "कार्य", "ಕೆಲಸ",
             "ಕಾರ್ಯ", "வேலை", "பணி", "పని", "కార్యం"),
    "next": ("next", "today", "tomorrow", "schedule", "recommend", "plan", "आज", "अगला", "ಮುಂದಿನ", "ಇಂದು",
             "அடுத்த", "இன்று", "తదుపరి", "ఈ రోజు"),
    "attendance": ("attendance", "check in", "checked in", "clocked in", "present", "check-in", "हाज़िरी", "हाजिरी",
                   "उपस्थिति", "ಹಾಜರಾತಿ", "ಹಾಜರು", "வருகை", "హాజరు"),
    "meal": ("meal", "meals", "food", "lunch", "menu", "eat", "खाना", "भोजन", "ಊಟ", "ಆಹಾರ", "உணவு", "சாப்பாடு",
             "భోజనం", "ఆహారం"),
    "overtime": ("overtime", "extra hours", "extra shift", "extra shifts", "ot", "ओवरटाइम", "अतिरिक्त काम", "ಓವರ್‌ಟೈಮ್",
                 "ಹೆಚ್ಚುವರಿ ಕೆಲಸ", "கூடுதல் வேலை", "கூடுதல் பணி", "ఓవర్‌టైమ్", "అదనపు పని"),
    "break": ("break", "lunch break", "विराम", "ब्रेक", "ವಿರಾಮ", "இடைவேளை", "విరామం"),
    "question": ("what", "when", "where", "how", "am i", "have i", "do i", "can i", "is there", "tell me", "show me",
                 "क्या", "कितना", "बताओ", "ಏನು", "ಎಷ್ಟು", "ತೋರಿಸಿ", "என்ன", "எவ்வளவு", "சொல்லுங்கள்",
                 "ఏమిటి", "ఎంత", "చెప్పండి"),
}

ROUTES = {
    "budget": {"budget": 2, "remaining": 1, "question": 1},
    "work": {"work": 2, "next": 1, "question": 1},
    "attendance": {"attendance": 2, "question": 1},
    "meal": {"meal": 2, "question": 1},
    "overtime": {"overtime": 2, "question": 1},
    "break": {"break": 2, "meal": 1, "question": 1},
}


def concept_patterns(terms):
    return re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, terms)) + r")(?!\w)")


PATTERNS = {name: concept_patterns(terms) for name, terms in CONCEPTS.items()}
CHANGE_REQUEST = concept_patterns(("approve", "reject", "record", "delete", "create", "update", "place an order",
                                   "request", "cancel", "mark", "start", "stop", "schedule a", "set", "submit"))

SCHEDULE_REVIEW = concept_patterns(("push", "move", "reschedule", "defer", "hold", "postpone", "delay"))
SITE_ACTIVITY = concept_patterns(("pour", "cast", "concrete", "mixer", "excavator", "crane", "hoist", "blockwork", "masonry"))
CONDITIONAL_SHIFT = concept_patterns(("until", "after", "instead", "unavailable", "cleared", "down", "broken"))


def equipment_schedule_review(text):
    return all(pattern.search(text) for pattern in (SCHEDULE_REVIEW, SITE_ACTIVITY, CONDITIONAL_SHIFT))


def semantic_question(text, original, role):
    if CHANGE_REQUEST.search(text):
        return None
    hits = {name: [match.span() for match in pattern.finditer(text)] for name, pattern in PATTERNS.items()}
    matched = {name for name, spans in hits.items() if spans}
    # Multiword phrases such as "extra work" and "lunch break" supply their own concept.
    for specific, general in (("overtime", "work"), ("break", "meal")):
        if hits[specific] and all(any(start <= first and last <= end for start, end in hits[specific])
                                  for first, last in hits[general]):
            matched.discard(general)
    if "question" not in matched and not original.rstrip().endswith(("?", "？")):
        return None
    matched.add("question")
    allowed = {"attendance", "meal", "overtime", "break", "work"} if role == "worker" else {"work", "budget"}
    vector = {name: 2 if name in allowed else 1 for name in matched}
    length = math.sqrt(sum(weight**2 for weight in vector.values()))
    scores = []
    for route in allowed & matched:
        prototype = ROUTES[route]
        dot = sum(weight * prototype.get(name, 0) for name, weight in vector.items())
        distance = math.sqrt(sum(weight**2 for weight in prototype.values()))
        scores.append((dot / (length * distance), route))
    scores.sort(reverse=True)
    if scores and scores[0][0] >= .82 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .08):
        return scores[0][1]
    return None
