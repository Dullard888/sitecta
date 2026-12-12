from __future__ import annotations

import json
import math
import sqlite3
from statistics import mean, pstdev

FEATURE_ALLOW = {
    "design_score", "business_score", "need_score", "money_score", "contact_score", "alive_score",
    "phone_count", "email_count", "messenger_count", "business_word_hits", "has_legal_entity",
    "has_cta", "has_prices", "has_address", "contact_page_count", "recent_activity",
    "noncommercial_hint", "old_tags", "legacy_embed", "tables", "inline_style_ratio",
    "deprecated_attrs", "http_only", "old_libraries", "fixed_wide_layout", "has_media_queries",
    "spacer_images", "horizontal_overflow", "tiny_text_ratio", "viewport_fit_ratio",
    "pagespeed_performance", "pagespeed_best_practices",
}


def _num(v):
    if isinstance(v, bool): return 1.0 if v else 0.0
    if isinstance(v, (int, float)): return float(v)
    return 0.0


def _features(row: sqlite3.Row) -> dict[str, float]:
    try: data = json.loads(row["features_json"] or "{}")
    except Exception: data = {}
    for key in ("design_score", "business_score", "need_score", "money_score", "contact_score", "alive_score"):
        try: data[key] = row[key]
        except Exception: pass
    return {k: _num(v) for k, v in data.items() if k in FEATURE_ALLOW}


def train_and_apply(con: sqlite3.Connection, min_per_class: int = 6, user_id: str | None = None) -> dict:
    params: list = []
    user_clause = ""
    if user_id is not None:
        user_clause = " AND COALESCE(f2.user_id,'')=?"
        params.append(str(user_id))
    labeled = con.execute(
        f"""SELECT l.rowid AS id,l.*,f.label
            FROM leads l JOIN feedback f ON f.id=(SELECT MAX(f2.id) FROM feedback f2 WHERE f2.domain=l.domain{user_clause})
            WHERE l.error IS NULL""", params,
    ).fetchall()
    positives = [r for r in labeled if int(r["label"]) == 1]
    negatives = [r for r in labeled if int(r["label"]) == 0]
    if len(positives) < min_per_class or len(negatives) < min_per_class:
        return {"trained": False, "user_id": user_id, "positives": len(positives), "negatives": len(negatives), "needed": min_per_class}

    all_rows = positives + negatives
    feat_names = sorted({k for r in all_rows for k in _features(r)})
    stats, weights = {}, {}
    for name in feat_names:
        vals = [_features(r).get(name, 0.0) for r in all_rows]
        mu, sd = mean(vals), (pstdev(vals) or 1.0)
        pos_mu = mean([_features(r).get(name, 0.0) for r in positives])
        neg_mu = mean([_features(r).get(name, 0.0) for r in negatives])
        w = max(-2.5, min(2.5, (pos_mu - neg_mu) / sd))
        if abs(w) >= 0.08:
            stats[name] = (mu, sd); weights[name] = w

    rows = con.execute("SELECT rowid AS id,* FROM leads WHERE error IS NULL").fetchall()
    updated = 0
    for row in rows:
        feats = _features(row); zsum = 0.0; norm = 0.0
        for name, w in weights.items():
            mu, sd = stats[name]; z = (feats.get(name, 0.0) - mu) / sd
            zsum += w * max(-3.0, min(3.0, z)); norm += abs(w)
        if not norm: continue
        raw = zsum / max(1.0, math.sqrt(norm))
        prob = 1.0 / (1.0 + math.exp(-max(-8.0, min(8.0, raw))))
        model_score = round(prob * 100)
        blend = min(0.45, 0.20 + len(all_rows) / 250.0)
        rank = round(row["lead_score"] * (1 - blend) + model_score * blend)
        if user_id is None:
            con.execute("UPDATE leads SET model_score=?,rank_score=? WHERE domain=?", (model_score, rank, row["domain"]))
        else:
            con.execute("""INSERT INTO user_rankings(user_id,domain,model_score,rank_score) VALUES(?,?,?,?)
                           ON CONFLICT(user_id,domain) DO UPDATE SET model_score=excluded.model_score,rank_score=excluded.rank_score,updated_at=CURRENT_TIMESTAMP""",
                        (str(user_id), row["domain"], model_score, rank))
        updated += 1
    if user_id is not None:
        con.execute("""INSERT INTO learning_profiles(user_id,weights_json,sample_count) VALUES(?,?,?)
                       ON CONFLICT(user_id) DO UPDATE SET weights_json=excluded.weights_json,sample_count=excluded.sample_count,updated_at=CURRENT_TIMESTAMP""",
                    (str(user_id), json.dumps(weights), len(all_rows)))
    con.commit()
    return {"trained": True, "user_id": user_id, "positives": len(positives), "negatives": len(negatives), "updated": updated,
            "top_weights": sorted(weights.items(), key=lambda x: abs(x[1]), reverse=True)[:10]}


def user_top_leads(con: sqlite3.Connection, user_id: str, limit: int = 100, min_score: int = 0):
    return con.execute(
        """SELECT l.rowid AS id,l.*,COALESCE(ur.rank_score,l.rank_score) AS personalized_rank
           FROM leads l LEFT JOIN user_rankings ur ON ur.domain=l.domain AND ur.user_id=?
           WHERE l.error IS NULL AND COALESCE(ur.rank_score,l.rank_score)>=?
           ORDER BY personalized_rank DESC,l.rank_score DESC LIMIT ?""",
        (str(user_id), int(min_score), int(limit)),
    ).fetchall()
