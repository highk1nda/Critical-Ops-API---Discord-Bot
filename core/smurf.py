from config.thresholds import (
    SMURF_KILLS_LOW,
    SMURF_KILLS_HIGH,
    SMURF_GAMES_LOW,
    SMURF_GAMES_HIGH,
    SMURF_KD_THRESHOLD,
    SMURF_WINRATE_THRESHOLD,
    SMURF_WEIGHT_KILLS,
    SMURF_WEIGHT_GAMES,
    SMURF_WEIGHT_KD,
    SMURF_WEIGHT_WINRATE,
)


def calculate_smurf_score(
    ranked_k: int,
    ranked_d: int,
    ranked_w: int,
    ranked_l: int,
    non_ranked_kills: int,
) -> float:
    """
    Returns a 0–100 score estimating smurf likelihood from pre-aggregated stats.

    Parameters
    ----------
    ranked_k, ranked_d, ranked_w, ranked_l : lifetime ranked kills/deaths/wins/losses
        (only from seasons with actual ranked activity)
    non_ranked_kills : combined casual + custom kills
    """
    total_ranked    = ranked_w + ranked_l
    kd: float       = round(ranked_k / ranked_d, 2) if ranked_d > 0 else float(ranked_k)
    ranked_winrate: float = round((ranked_w / total_ranked) * 100, 2) if total_ranked > 0 else 0.0
    ranked_games: int     = total_ranked

    if non_ranked_kills < SMURF_KILLS_LOW:
        f1 = 1.0
    elif non_ranked_kills <= SMURF_KILLS_HIGH:
        f1 = max(0.0, 1 - (non_ranked_kills - SMURF_KILLS_LOW) / (SMURF_KILLS_HIGH - SMURF_KILLS_LOW))
    else:
        f1 = 0.0

    if ranked_games < SMURF_GAMES_LOW:
        f2 = 1.0
    elif ranked_games <= SMURF_GAMES_HIGH:
        f2 = max(0.0, 1 - ranked_games / SMURF_GAMES_HIGH)
    else:
        f2 = 0.0

    f3 = 1.0 if kd >= SMURF_KD_THRESHOLD else (kd / SMURF_KD_THRESHOLD if kd > 0 else 0.0)
    f4 = (
        1.0
        if ranked_winrate >= SMURF_WINRATE_THRESHOLD
        else (ranked_winrate / SMURF_WINRATE_THRESHOLD if ranked_winrate > 0 else 0.0)
    )

    if (
        non_ranked_kills < SMURF_KILLS_LOW
        and ranked_games < SMURF_GAMES_LOW
        and kd >= SMURF_KD_THRESHOLD
        and ranked_winrate >= SMURF_WINRATE_THRESHOLD
    ):
        return 100.0

    score = (
        SMURF_WEIGHT_KILLS * f1
        + SMURF_WEIGHT_GAMES * f2
        + SMURF_WEIGHT_KD * f3
        + SMURF_WEIGHT_WINRATE * f4
    )
    return round(min(score, 100), 2)
