from flask import Flask, render_template, request
import pandas as pd
from datetime import datetime, timedelta
import re

app = Flask(__name__)

# -----------------------------
# Load data
# -----------------------------
events_df = pd.read_csv("events.csv")
packages_df = pd.read_csv("packages.csv")

# -----------------------------
# NLP helpers for chat
# -----------------------------
CATEGORIES = {
    "sports": ["sport", "sports", "game", "match", "football", "soccer", "basketball", "tennis", "run", "running"],
    "culture": ["culture", "museum", "art", "gallery", "exhibition", "history", "castle"],
    "music": ["music", "concert", "band", "dj", "jazz", "rock", "piano", "opera"],
    "nature": ["nature", "hike", "hiking", "forest", "park", "outdoor"],
    "family": ["family", "kids", "children", "child"],
    "nightlife": ["nightlife", "club", "party", "night out", "bar"],
    "gastro": ["food", "eat", "dinner", "restaurant", "wine", "tasting", "beer"],
    "business": ["business", "networking", "startup", "pitch", "conference"],
    "community": ["community", "locals", "meet people", "social"],
    "entertainment": ["show", "movie", "cinema", "theatre", "theater", "comedy"]
}

MOODS = {
    "romantic": ["romantic", "date", "couple"],
    "energetic": ["energetic", "party", "dance", "intense"],
    "relaxed": ["relaxed", "chill", "calm", "quiet"],
    "fun": ["fun", "funny", "laugh", "good vibes"]
}


def next_saturday(today=None):
    if today is None:
        today = datetime.today()
    days_ahead = (5 - today.weekday()) % 7  # 5 = Saturday
    if days_ahead == 0:
        days_ahead = 7
    return (today + timedelta(days=days_ahead)).strftime("%Y-%m-%d")


def parse_message(message: str):
    """
    Extract interests, mood, max_price, date, trip_days from a free-text message.
    """
    msg = message.lower()
    interests = []
    mood = None
    max_price = None
    date = None
    trip_days = None

    # interests
    for cat, keywords in CATEGORIES.items():
        if any(k in msg for k in keywords):
            interests.append(cat)

    # mood
    for m, keywords in MOODS.items():
        if any(k in msg for k in keywords):
            mood = m

    # price (first integer, optional €)
    m_price = re.search(r"\b(\d{1,3})\s?€?", msg)
    if m_price:
        max_price = int(m_price.group(1))

    # trip days (e.g. "7 days", "5 day trip", "a week")
    m_days = re.search(r"(\d{1,2})\s*day", msg)
    if m_days:
        trip_days = int(m_days.group(1))
    elif "a week" in msg or "one week" in msg or "7 days" in msg:
        trip_days = 7

    # dates simples
    if "today" in msg:
        date = datetime.today().strftime("%Y-%m-%d")
    elif "tomorrow" in msg:
        date = (datetime.today() + timedelta(days=1)).strftime("%Y-%m-%d")
    elif "this weekend" in msg or "weekend" in msg:
        date = next_saturday()

    return interests, mood, max_price, date, trip_days


# -----------------------------
# Scoring for events
# -----------------------------
def score_event(row, interests, mood, max_price):
    score = 0
    base_match = False

    if interests:
        if row["category"] in interests:
            score += 2
            base_match = True

    if mood:
        if row["mood"] == mood:
            score += 2
            base_match = True

    if max_price is not None and row["price"] <= max_price:
        score += 1

    rating = row.get("rating", 0)
    score += float(rating) / 5.0  # normalize 0–1

    # si user a donné intérêts ou mood mais aucun match => rejet
    if (interests or mood) and not base_match:
        return -1

    return score


# -----------------------------
# Package recommender (7 days)
# -----------------------------
def recommend_packages(trip_days, interests, mood, max_price):
    """
    Retourne une liste de packages pertinents (max 3).
    On utilise packages.csv, uniquement pour des séjours >= 7 jours.
    """
    if not trip_days or trip_days < 7:
        return []

    df = packages_df.copy()

    # filter by duration
    df = df[df["duration_days"] >= trip_days]
    if df.empty:
        return []

    scores = []
    for _, row in df.iterrows():
        s = 0
        # mood match
        if mood and isinstance(row["main_mood"], str) and row["main_mood"] == mood:
            s += 2
        # mapping simple intérêts -> theme
        if interests:
            if "culture" in interests and "culture" in row["theme"]:
                s += 1.5
            if "sports" in interests and "active" in row["theme"]:
                s += 1.5
            if "family" in interests and "family" in row["theme"]:
                s += 1.5
            if "gastro" in interests and "romantic" in row["theme"]:
                s += 1  # wine/food in romantic trip

        scores.append(s)

    df = df.assign(score=scores).sort_values(by="score", ascending=False)
    df = df[df["score"] > 0]

    if df.empty:
        return []

    packages = []
    for _, row in df.head(3).iterrows():
        days = []
        for i in range(1, 8):
            col = f"day{i}"
            if pd.notna(row[col]):
                days.append({"number": i, "description": row[col]})
        packages.append({
            "id": int(row["id"]),
            "name": row["name"],
            "theme": row["theme"],
            "main_mood": row["main_mood"],
            "target_group": row["target_group"],
            "duration_days": int(row["duration_days"]),
            "approx_price": int(row["approx_price"]),
            "days": days
        })
    return packages


# -----------------------------
# Bot message for chat
# -----------------------------
def build_bot_message(user_input, events, interests, mood, max_price, date, trip_days, packages):
    if not user_input:
        return ""

    parts = []

    # intro based on what was understood
    intro_bits = []
    if interests:
        intro_bits.append(f"**{', '.join(interests)}** topics")
    if mood:
        intro_bits.append(f"a **{mood}** mood")
    if max_price is not None:
        intro_bits.append(f"budget up to **{max_price} €**")
    if date:
        intro_bits.append(f"starting from **{date}**")
    if trip_days:
        intro_bits.append(f"for **{trip_days} days**")

    if intro_bits:
        parts.append("I understood that you're looking for " + ", ".join(intro_bits) + ".")
    else:
        parts.append("I'll suggest a few interesting things to do in Koblenz.")

    # events
    if events:
        parts.append("Here are some individual events you might like:")
        for e in events[:3]:
            parts.append(f"- **{e['title']}** on {e['date']} at {e['time']} "
                         f"({e['location']}, {e['price']} €)")
    else:
        parts.append("I couldn't find specific events matching those filters, "
                     "but we can adjust the date or preferences.")

    # packages
    if packages:
        best = packages[0]
        parts.append("")
        parts.append(f"Since you're planning a longer stay, I also recommend this "
                     f"**{best['duration_days']}-day package**:")
        parts.append(f"**{best['name']}** (~{best['approx_price']} €)")
        for d in best["days"][:3]:
            parts.append(f"- Day {d['number']}: {d['description']}")
        parts.append("You can see the full 7-day program on the website.")
    elif trip_days and trip_days >= 7:
        parts.append("I couldn't match a specific 7-day package to your preferences, "
                     "but Koblenz Tourism could easily build one based on these ideas.")

    parts.append("")
    parts.append("If this is not what you had in mind, just tell me more and I'll refine the suggestions.")

    return "\n".join(parts)


# -----------------------------
# Routes
# -----------------------------
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        interests = request.form.getlist("interests")
        mood = request.form.get("mood") or None
        max_price_raw = request.form.get("max_price")
        max_price = int(max_price_raw) if max_price_raw else None
        date_raw = request.form.get("date") or None
        trip_days_raw = request.form.get("trip_days")
        trip_days = int(trip_days_raw) if trip_days_raw else None

        df_base = events_df.copy()

        if date_raw:
            df_base = df_base[df_base["date"] >= date_raw]

        def compute_recos(df_source, interests_arg, mood_arg):
            if df_source.empty:
                return df_source
            df = df_source.copy()
            df["score"] = df.apply(
                lambda row: score_event(row, interests_arg, mood_arg, max_price),
                axis=1
            )
            df = df[df["score"] > 0].sort_values(by="score", ascending=False)
            return df

        df_result = compute_recos(df_base, interests, mood)

        if df_result.empty and not df_base.empty:
            df_result = compute_recos(df_base, [], None)

        if df_result.empty:
            df_result = compute_recos(events_df, interests, mood)

        events = df_result.to_dict(orient="records")

        packages = recommend_packages(trip_days, interests, mood, max_price)

        return render_template(
            "results.html",
            events=events,
            interests_selected=interests,
            mood_selected=mood,
            max_price=max_price,
            date_selected=date_raw,
            trip_days=trip_days,
            packages=packages
        )

    categories = sorted(events_df["category"].unique())
    moods = sorted(events_df["mood"].unique())
    return render_template("index.html", categories=categories, moods=moods)


@app.route("/chat", methods=["GET", "POST"])
def chat():
    events = []
    user_input = ""
    bot_message = ""
    packages = []

    if request.method == "POST":
        user_input = request.form.get("message", "").strip()

        if user_input:
            interests, mood, max_price, date, trip_days = parse_message(user_input)

            df_base = events_df.copy()
            if date:
                df_base = df_base[df_base["date"] >= date]

            def compute_recos(df_source, interests_arg, mood_arg):
                if df_source.empty:
                    return df_source
                df = df_source.copy()
                df["score"] = df.apply(
                    lambda row: score_event(row, interests_arg, mood_arg, max_price),
                    axis=1
                )
                df = df[df["score"] > 0].sort_values(by="score", ascending=False)
                return df

            df_result = compute_recos(df_base, interests, mood)
            if df_result.empty and not df_base.empty:
                df_result = compute_recos(df_base, [], None)
            if df_result.empty:
                df_result = compute_recos(events_df, interests, mood)

            events = df_result.to_dict(orient="records")

            packages = recommend_packages(trip_days, interests, mood, max_price)

            bot_message = build_bot_message(
                user_input, events, interests, mood, max_price, date, trip_days, packages
            )

    return render_template("chat.html", events=events, user_input=user_input, bot_message=bot_message)


if __name__ == "__main__":
    app.run(debug=True)
