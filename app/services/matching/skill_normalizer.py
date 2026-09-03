import re
import math
from typing import List, Set, Dict, Tuple

# Extended dictionary of technical skill canonical mappings
SKILL_ALIASES: Dict[str, str] = {
    # Frontend
    "react": "react",
    "reactjs": "react",
    "react.js": "react",
    "vue": "vue",
    "vuejs": "vue",
    "vue.js": "vue",
    "angular": "angular",
    "angularjs": "angular",
    "next": "next.js",
    "nextjs": "next.js",
    "next.js": "next.js",
    "typescript": "typescript",
    "ts": "typescript",
    "javascript": "javascript",
    "js": "javascript",
    "html": "html",
    "html5": "html",
    "css": "css",
    "css3": "css",
    "tailwind": "tailwind css",
    "tailwindcss": "tailwind css",
    
    # Backend & Languages
    "python": "python",
    "python3": "python",
    "node": "node.js",
    "nodejs": "node.js",
    "node.js": "node.js",
    "express": "express.js",
    "expressjs": "express.js",
    "fastapi": "fastapi",
    "django": "django",
    "flask": "flask",
    "java": "java",
    "springboot": "spring boot",
    "spring-boot": "spring boot",
    "c#": "c#",
    ".net": "dotnet",
    "dotnet": "dotnet",
    "golang": "go",
    "go": "go",
    "cpp": "c++",
    "c++": "c++",

    # Databases
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "mongo": "mongodb",
    "mongodb": "mongodb",
    "redis": "redis",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "supabase": "supabase",
    "sqlite3": "sqlite",

    # Cloud & DevOps & Tools
    "aws": "aws",
    "amazon web services": "aws",
    "gcp": "gcp",
    "google cloud": "gcp",
    "azure": "azure",
    "docker": "docker",
    "k8s": "kubernetes",
    "kubernetes": "kubernetes",
    "git": "git",
    "github": "git",
    "gitlab": "git",
    "rest": "rest api",
    "restful": "rest api",
    "rest api": "rest api",
    "graphql": "graphql"
}

def normalize_skill(skill: str) -> str:
    """Normalizes a skill string to its canonical representation."""
    cleaned = skill.lower().strip()
    if cleaned in SKILL_ALIASES:
        return SKILL_ALIASES[cleaned]
    cleaned_no_punct = re.sub(r'[\.\-\_\s]+', '', cleaned)
    if cleaned_no_punct in SKILL_ALIASES:
        return SKILL_ALIASES[cleaned_no_punct]
    return cleaned

def normalize_skill_set(skills: List[str]) -> Set[str]:
    """Converts a list of skills into a set of normalized canonical skills."""
    if not skills:
        return set()
    return {normalize_skill(s) for s in skills if s and s.strip()}

def match_skills_fuzzy(candidate_skills: List[str], job_skills: List[str]) -> Tuple[List[str], List[str], float]:
    """
    Computes normalized skill matching.
    Returns: (matched_skills, missing_skills, match_ratio)
    """
    cand_norm = normalize_skill_set(candidate_skills)
    job_norm = normalize_skill_set(job_skills)

    if not job_norm:
        return [], list(cand_norm), 0.0

    matched = cand_norm.intersection(job_norm)
    missing = job_norm.difference(cand_norm)

    ratio = len(matched) / len(job_norm)
    return [s.title() for s in matched], [s.title() for s in missing], ratio

def calculate_bm25_relevance(query_terms: List[str], document_text: str, k1: float = 1.5, b: float = 0.75) -> float:
    """
    Calculates BM25 relevance score for query terms against a target document text.
    """
    if not query_terms or not document_text:
        return 0.0

    doc_words = [normalize_skill(w) for w in re.findall(r'\b\w+\b', document_text.lower())]
    if not doc_words:
        return 0.0

    doc_len = len(doc_words)
    avg_doc_len = 150.0  # Average job description word count heuristic

    score = 0.0
    doc_word_counts = {}
    for w in doc_words:
        doc_word_counts[w] = doc_word_counts.get(w, 0) + 1

    for term in query_terms:
        norm_term = normalize_skill(term)
        tf = doc_word_counts.get(norm_term, 0)
        if tf > 0:
            idf = 1.0
            num = tf * (k1 + 1)
            den = tf + k1 * (1 - b + b * (doc_len / avg_doc_len))
            score += idf * (num / den)

    max_possible = len(query_terms) * (k1 + 1)
    normalized_score = min(1.0, score / max_possible) if max_possible > 0 else 0.0
    return normalized_score
