import sqlite3
import os
from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'Gabe is the best'

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "BowlingStats.db")

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('''CREATE TABLE IF NOT EXISTS games
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             username TEXT,
             date TEXT,
             final_score INTEGER,
             rolls TEXT,
             leaves TEXT)''')
        # Tracks spare attempts and conversions per leave pattern
        cursor.execute('''CREATE TABLE IF NOT EXISTS spare_tracking
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             username TEXT,
             leave TEXT,
             converted INTEGER)''')
        # Quick score entry: just a final score with a category
        cursor.execute('''CREATE TABLE IF NOT EXISTS quick_scores
            (id INTEGER PRIMARY KEY AUTOINCREMENT,
             username TEXT,
             date TEXT,
             final_score INTEGER,
             category TEXT)''')
        conn.commit()

init_db()

# --- Bowling Logic ---

def CalculateScore(rolls):
    frame_scores = []
    total = 0
    idx = 0

    for frame in range(10):
        if idx >= len(rolls):
            frame_scores.append(None)
            continue

        if rolls[idx] == 10:  # STRIKE
            if idx + 2 < len(rolls):
                frame_total = 10 + rolls[idx+1] + rolls[idx+2]
                total += frame_total
                frame_scores.append(total)
                idx += 1
            else:
                frame_scores.append(None)
                idx += 1
        elif idx + 1 < len(rolls):
            if rolls[idx] + rolls[idx+1] == 10:  # SPARE
                if idx + 2 < len(rolls):
                    frame_total = 10 + rolls[idx+2]
                    total += frame_total
                    frame_scores.append(total)
                    idx += 2
                else:
                    frame_scores.append(None)
                    idx += 2
            else:  # OPEN FRAME
                frame_total = rolls[idx] + rolls[idx+1]
                total += frame_total
                frame_scores.append(total)
                idx += 2
        else:
            frame_scores.append(None)
            break

    while len(frame_scores) < 10:
        frame_scores.append(None)

    return total, frame_scores


def SaveGame(username, rolls, final_score, leaves):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        date_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        rolls_str = ",".join(map(str, rolls))
        leaves_str = " | ".join(leaves)
        cursor.execute(
            "INSERT INTO games (username, date, final_score, rolls, leaves) VALUES (?, ?, ?, ?, ?)",
            (username, date_str, final_score, rolls_str, leaves_str)
        )
        conn.commit()


def SaveSpareAttempt(username, leave, converted):
    """Record whether a spare leave was converted (1) or missed (0)."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO spare_tracking (username, leave, converted) VALUES (?, ?, ?)",
            (username, leave, 1 if converted else 0)
        )
        conn.commit()


def GetSpareProbabilities(username):
    """
    Returns a dict: { leave_str: {"attempts": N, "conversions": N, "pct": float} }
    """
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT leave, converted FROM spare_tracking WHERE username = ?",
            (username,)
        )
        rows = cursor.fetchall()

    stats = {}
    for leave, converted in rows:
        if leave not in stats:
            stats[leave] = {"attempts": 0, "conversions": 0}
        stats[leave]["attempts"] += 1
        stats[leave]["conversions"] += converted

    for leave, s in stats.items():
        s["pct"] = round(100 * s["conversions"] / s["attempts"], 1) if s["attempts"] > 0 else 0.0

    return stats


# --- Routes ---

@app.route('/calculate', methods=['POST'])
def calculate():
    if 'username' not in session:
        return jsonify({"error": "No user session"}), 403

    data = request.json
    standing = data.get('standing_pins', [])
    rolls = session.get('rolls', [])
    frame = session.get('current_frame', 1)
    ball = session.get('ball_in_frame', 1)
    prev_remaining = session.get('pins_remaining', 10)

    pins_hit = prev_remaining - len(standing)
    rolls.append(pins_hit)

    # --- Track leaves and spare outcomes ---
    current_leave = None
    spare_prob = None  # probability to return to the frontend

    if ball == 1:
        if pins_hit < 10:
            # Left a spare — record the leave in session for later
            leave_str = str(sorted(standing))
            session['current_leave'] = leave_str
            session['leaves'].append(leave_str)

            # Look up historical probability for this leave
            probs = GetSpareProbabilities(session['username'])
            if leave_str in probs:
                spare_prob = probs[leave_str]
            else:
                spare_prob = {"attempts": 0, "conversions": 0, "pct": None}
        else:
            session['current_leave'] = None  # strike, no leave

    elif ball == 2 and frame < 10:
        # Second ball in frames 1–9: did they convert?
        leave_str = session.get('current_leave')
        if leave_str:
            converted = (len(standing) == 0)
            SaveSpareAttempt(session['username'], leave_str, converted)
            session['current_leave'] = None

    # 10th frame spare tracking: ball 2 after a non-strike first ball
    elif frame == 10 and ball == 2:
        leave_str = session.get('current_leave')
        if leave_str:
            converted = (len(standing) == 0)
            SaveSpareAttempt(session['username'], leave_str, converted)
            session['current_leave'] = None

    # --- Advance frame/ball state ---
    game_finished = False

    if frame < 10:
        if pins_hit == 10 and ball == 1:
            session['current_frame'] = frame + 1
            session['pins_remaining'] = 10
            session['ball_in_frame'] = 1
        elif ball == 2:
            session['current_frame'] = frame + 1
            session['ball_in_frame'] = 1
            session['pins_remaining'] = 10
        else:
            session['ball_in_frame'] = 2
            session['pins_remaining'] = len(standing)
    else:
        if ball == 1:
            session['ball_in_frame'] = 2
            session['pins_remaining'] = 10 if pins_hit == 10 else len(standing)
        elif ball == 2:
            if sum(rolls[-2:]) >= 10:
                session['ball_in_frame'] = 3
                session['pins_remaining'] = 10
            else:
                game_finished = True
        elif ball == 3:
            game_finished = True

    session['rolls'] = rolls
    current_total, display_scores = CalculateScore(rolls)

    if game_finished:
        SaveGame(session['username'], rolls, current_total, session['leaves'])
        session['rolls'] = []
        session['current_frame'] = 1
        session['ball_in_frame'] = 1
        session['pins_remaining'] = 10
        session['leaves'] = []
        session['current_leave'] = None

    return jsonify({
        "pins_hit": pins_hit,
        "total_score": current_total,
        "frame_scores": display_scores,
        "frame": session.get('current_frame'),
        "ball": session.get('ball_in_frame'),
        "game_over": game_finished,
        "spare_prob": spare_prob
    })


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))


@app.route('/')
def index():
    if 'username' not in session:
        return render_template('login.html')
    return render_template('index.html')


@app.route('/reset_stats', methods=['POST'])
def reset_stats():
    if 'username' in session:
        user = session['username']
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM games WHERE username = ?", (user,))
            cursor.execute("DELETE FROM spare_tracking WHERE username = ?", (user,))
            cursor.execute("DELETE FROM quick_scores WHERE username = ?", (user,))
            conn.commit()
    return jsonify({"status": "success"})


@app.route('/reset', methods=['POST'])
def reset_game():
    session['rolls'] = []
    session['current_frame'] = 1
    session['ball_in_frame'] = 1
    session['pins_remaining'] = 10
    session['leaves'] = []
    session['current_leave'] = None
    return jsonify({"status": "reset"})


@app.route('/login', methods=['POST'])
def login():
    user_name = request.form.get('username')
    if user_name:
        session.clear()
        session['username'] = user_name.strip()
        session['rolls'] = []
        session['current_frame'] = 1
        session['ball_in_frame'] = 1
        session['pins_remaining'] = 10
        session['leaves'] = []
        session['current_leave'] = None
        return redirect(url_for('index'))
    return redirect(url_for('index'))


# --- Quick Score Routes ---

@app.route('/quick_score', methods=['POST'])
def quick_score():
    """Save a game score without any frame-by-frame detail."""
    if 'username' not in session:
        return jsonify({"error": "No user session"}), 403

    data = request.json
    score = data.get('score')
    category = data.get('category', 'practice').strip().lower()

    # Validate score
    if score is None:
        return jsonify({"error": "Score is required"}), 400
    try:
        score = int(score)
    except (ValueError, TypeError):
        return jsonify({"error": "Score must be a number"}), 400
    if not (0 <= score <= 300):
        return jsonify({"error": "Score must be between 0 and 300"}), 400
    if category not in ('league', 'practice', 'tournament'):
        return jsonify({"error": "Invalid category"}), 400

    username = session['username']
    date_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO quick_scores (username, date, final_score, category) VALUES (?, ?, ?, ?)",
            (username, date_str, score, category)
        )
        conn.commit()

    return jsonify({"status": "saved", "score": score, "category": category, "date": date_str})


@app.route('/quick_scores', methods=['GET'])
def get_quick_scores():
    """Return all quick scores for the current user."""
    if 'username' not in session:
        return jsonify({"error": "No user session"}), 403

    username = session['username']
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, date, final_score, category FROM quick_scores WHERE username = ? ORDER BY id DESC",
            (username,)
        )
        rows = cursor.fetchall()

    scores = [
        {"id": r[0], "date": r[1], "score": r[2], "category": r[3] or "practice"}
        for r in rows
    ]
    return jsonify({"scores": scores})


@app.route('/quick_score/<int:score_id>', methods=['DELETE'])
def delete_quick_score(score_id):
    """Delete a specific quick score entry."""
    if 'username' not in session:
        return jsonify({"error": "No user session"}), 403

    username = session['username']
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # Only delete if it belongs to this user
        cursor.execute(
            "DELETE FROM quick_scores WHERE id = ? AND username = ?",
            (score_id, username)
        )
        conn.commit()

    return jsonify({"status": "deleted"})


@app.route('/stats')
def stats():
    if 'username' not in session:
        return redirect(url_for('index'))

    user = session['username']

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT MAX(final_score), AVG(final_score), COUNT(*) FROM games WHERE username = ?",
            (user,)
        )
        row = cursor.fetchone()

        cursor.execute(
            "SELECT date, final_score, rolls, leaves FROM games WHERE username = ? ORDER BY id DESC",
            (user,)
        )
        rows = cursor.fetchall()

        # Fetch quick scores for the stats page
        cursor.execute(
            "SELECT id, date, final_score, category FROM quick_scores WHERE username = ? ORDER BY id DESC",
            (user,)
        )
        quick_rows = cursor.fetchall()

    # Spare probabilities from the tracking table
    spare_probs = GetSpareProbabilities(user)

    # Legacy spare_stats (frequency count) kept for backwards compatibility
    spare_stats = {}
    for r in rows:
        leaves_list = r[3].split(" | ") if r[3] else []
        for leave in leaves_list:
            if leave:
                spare_stats[leave] = spare_stats.get(leave, 0) + 1

    # Quick score list with category
    quick_scores_list = [{"id": r[0], "date": r[1], "score": r[2], "category": r[3] or "practice"} for r in quick_rows]
    quick_count = len(quick_rows)

    return render_template(
        'stats.html',
        username=user,
        high=row[0] if row[0] is not None else 0,
        avg=round(row[1], 1) if row[1] is not None else 0,
        count=row[2],
        history=rows,
        spare_stats=spare_stats,
        spare_probs=spare_probs,
        quick_scores=quick_scores_list,
        quick_count=quick_count
    )


@app.route('/game_state')
def game_state():
    if 'username' not in session:
        return jsonify({"error": "No session"}), 403

    rolls = session.get('rolls', [])
    current_total, display_scores = CalculateScore(rolls)

    return jsonify({
        "total_score": current_total,
        "frame_scores": display_scores,
        "frame": session.get('current_frame', 1),
        "ball": session.get('ball_in_frame', 1),
    })


if __name__ == '__main__':
    app.run()
