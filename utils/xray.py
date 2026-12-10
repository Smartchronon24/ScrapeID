"""Google X-Ray query construction for LinkedIn profile discovery."""

from core.models import TargetQuery


def build_linkedin_xray_query(query: TargetQuery) -> str:
    """Build a LinkedIn-focused Google query from available identity attributes."""
    terms: list[str] = ["site:linkedin.com/in/"]

    name = query.name.strip() if query.name else ""
    if not name and query.email and "@" in query.email:
        name = query.email.partition("@")[0].strip()
    if name:
        terms.append(_quoted(name))

    company = query.company.strip() if query.company else ""
    keywords = query.keywords.strip() if query.keywords else ""
    context_terms = [
        term.strip()
        for term in (query.company, query.role, query.keywords, query.location)
        if term and term.strip()
    ]
    if not company and not keywords and query.email and "@" in query.email:
        email_domain = query.email.rpartition("@")[2]
        if email_domain:
            context_terms.append(email_domain)

    seen: set[str] = set()
    for term in context_terms:
        normalized = term.casefold().strip()
        if normalized and normalized not in seen:
            terms.append(_quoted(term))
            seen.add(normalized)

    return " ".join(terms)


def _quoted(value: str) -> str:
    """Quote a search phrase while escaping embedded quotation marks."""
    escaped = value.replace('"', "").strip()
    return f'"{escaped}"'
