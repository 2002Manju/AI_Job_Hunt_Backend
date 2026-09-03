import math
from typing import List, Optional

def cosine_similarity(vec_a: Optional[List[float]], vec_b: Optional[List[float]]) -> float:
    """
    Computes cosine similarity between two vector embeddings.
    Returns float value between 0.0 and 1.0 (clamped).
    """
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0

    dot_product = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    sim = dot_product / (norm_a * norm_b)
    # Clamp cosine similarity between 0.0 and 1.0 with rounding for floating-point precision
    return max(0.0, min(1.0, round(float(sim), 6)))
