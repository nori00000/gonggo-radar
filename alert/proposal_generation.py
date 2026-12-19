"""Deterministic weekly data-only weight proposal from recorded card votes."""

import copy
import json
from collections import defaultdict

from .classifier import DOMAIN_KEYWORDS
from .config import get_config
from .rule_weights import validate_weights


def propose(db, week, current):
    proposal = copy.deepcopy(validate_weights(current))
    votes = db.execute("""SELECT f.value,c.source,c.domain,c.keywords FROM feedback f
        JOIN cards c ON c.chat_id=f.chat_id AND c.message_id=f.message_id
        WHERE f.id IN (SELECT MAX(id) FROM feedback WHERE week=? AND kind IN ('y','n')
            GROUP BY item_id,user_id)""", (week,)).fetchall()
    counts = defaultdict(int)
    config = get_config()
    known_sources = set(config.crawler.sources)
    known_keywords = set(config.keywords.boost)
    for row in votes:
        delta = 1 if row["value"] == "relevant" else -1
        if row["source"] in known_sources:
            counts["sources", row["source"]] += delta
        if row["domain"] in DOMAIN_KEYWORDS:
            counts["domains", row["domain"]] += delta
        for keyword in json.loads(row["keywords"]):
            if keyword in known_keywords:
                counts["keywords", keyword] += delta
    changes = []
    for (category, name), net in sorted(counts.items()):
        if net == 0:
            continue
        old = proposal[category].get(name, 1.0)
        new = round(max(0.5, min(1.5, old + (0.05 if net > 0 else -0.05))), 2)
        if new != old:
            proposal[category][name] = new
            changes.append((category, name, old, new))
    return validate_weights(proposal), changes
