# role_synonym_registry.py
"""
Role Synonym Registry — Maps job titles to canonical role groups.
Used to expand role matching so 'Software Engineer II' matches 'Full Stack Developer'.
"""

ROLE_SYNONYM_GROUPS = [
    # Full Stack Developer group
    {
        "canonical": "full stack developer",
        "synonyms": [
            "full stack engineer", "fullstack developer", "fullstack engineer",
            "full-stack developer", "full-stack engineer",
            "software engineer", "software developer", "swe", "sde",
            "product engineer", "application developer", "web developer",
            "software engineer i", "software engineer ii", "software engineer iii",
            "associate software engineer", "junior software engineer",
            "member of technical staff", "mts", "mts-1", "mts-2",
            "engineer i", "engineer ii", "software development engineer",
            "software development engineer i", "software development engineer ii",
        ]
    },
    # Frontend Developer group
    {
        "canonical": "frontend developer",
        "synonyms": [
            "frontend engineer", "front end developer", "front end engineer",
            "front-end developer", "front-end engineer",
            "ui developer", "ui engineer", "ui/ux developer",
            "react developer", "react engineer", "react.js developer",
            "angular developer", "vue developer",
            "javascript developer", "typescript developer",
            "web developer", "web engineer",
        ]
    },
    # Backend Developer group
    {
        "canonical": "backend developer",
        "synonyms": [
            "backend engineer", "back end developer", "back end engineer",
            "back-end developer", "back-end engineer",
            "server-side developer", "api developer", "api engineer",
            "node.js developer", "python developer", "java developer",
            "golang developer", "django developer", "fastapi developer",
            "spring boot developer", "microservices engineer",
        ]
    },
    # Data Engineer group
    {
        "canonical": "data engineer",
        "synonyms": [
            "data developer", "data platform engineer", "etl developer",
            "data pipeline engineer", "analytics engineer",
            "big data engineer", "spark engineer", "hadoop developer",
        ]
    },
    # DevOps Engineer group
    {
        "canonical": "devops engineer",
        "synonyms": [
            "site reliability engineer", "sre", "platform engineer",
            "infrastructure engineer", "cloud engineer", "cloud developer",
            "devsecops engineer", "mlops engineer",
        ]
    },
    # Mobile Developer group
    {
        "canonical": "mobile developer",
        "synonyms": [
            "mobile engineer", "android developer", "android engineer",
            "ios developer", "ios engineer", "react native developer",
            "flutter developer", "cross platform developer",
        ]
    },
    # AI/ML Engineer group
    {
        "canonical": "machine learning engineer",
        "synonyms": [
            "ml engineer", "ai engineer", "artificial intelligence engineer",
            "deep learning engineer", "nlp engineer",
            "computer vision engineer", "data scientist",
            "applied scientist", "research engineer",
        ]
    },
    # QA Engineer group
    {
        "canonical": "qa engineer",
        "synonyms": [
            "quality assurance engineer", "test engineer", "automation engineer",
            "sdet", "software development engineer in test",
            "qa automation engineer", "qa analyst",
        ]
    },
]


def get_role_synonyms(role: str) -> set:
    """
    Returns all synonyms for a given role title (including the role itself).
    """
    role_lower = role.lower().strip()
    all_synonyms = {role_lower}
    for group in ROLE_SYNONYM_GROUPS:
        group_terms = {group["canonical"]} | set(group["synonyms"])
        if role_lower in group_terms:
            all_synonyms.update(group_terms)
            break
        # Partial match — if the role contains any group term
        for term in group_terms:
            if term in role_lower or role_lower in term:
                all_synonyms.update(group_terms)
                break
    return all_synonyms


def roles_are_synonymous(role_a: str, role_b: str) -> bool:
    """
    Returns True if role_a and role_b belong to the same synonym group.
    """
    synonyms_a = get_role_synonyms(role_a)
    return role_b.lower().strip() in synonyms_a
