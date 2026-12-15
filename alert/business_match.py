"""Suggested applicant entity, based on business area rather than eligibility claims."""

from .classifier import DomainClassifier


ENTITY_BY_DOMAIN = {
    "moss_agriculture": "네이처커뮤니티",
    "landscape": "어반정글",
    "healing": "어반정글",
    "manufacturing": "어반정글",
    "public_procurement": "어반정글",
    "forest_social_economy": "어반정글",
    "ai_training": "더프로메테우스",
    "ai_voucher": "sociai",
    "ai_rnd": "sociai",
    "ai_digital": "sociai",
}


def suggested_entity(text: str) -> str:
    """Return a review suggestion; actual eligibility needs the source notice."""
    domain, _ = DomainClassifier().classify_text(text)
    return ENTITY_BY_DOMAIN.get(domain, "어반정글")
