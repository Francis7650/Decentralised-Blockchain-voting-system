# app.py - Fixed Version with Complete Election Reset
from flask import Flask, render_template, request, redirect, url_for, session, flash
from datetime import datetime
from flask_pymongo import PyMongo
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from bson.objectid import ObjectId
from web3 import Web3
import json
import os
import logging

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "supersecretlocalkey")

# Security Configuration
app.config['SESSION_COOKIE_SECURE'] = False
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 1800  # 30 minutes

# Logging Configuration
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

#  MongoDB
app.config["MONGO_URI"] = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/voting_system")
mongo = PyMongo(app)

users_col = mongo.db.users
candidates_col = mongo.db.candidates
voters_col = mongo.db.voters
votes_col = mongo.db.votes
voting_schedule_col = mongo.db.voting_schedule
election_status_col = mongo.db.election_status  # NEW: Track election status

#  Blockchain
RPC_URL = os.getenv("GANACHE_RPC", "http://127.0.0.1:8545")
w3 = Web3(Web3.HTTPProvider(RPC_URL))

if not w3.is_connected():
    logger.error("Blockchain not connected. Running in offline mode.")
    contract = None
    admin_account = None
else:
    logger.info(" Connected to Ganache blockchain")
    try:
        with open("voting_abi.json", "r") as f:
            loaded = json.load(f)
            if isinstance(loaded, list):
                contract_abi = loaded
            elif "abi" in loaded:
                contract_abi = loaded["abi"]
            else:
                raise ValueError("Invalid ABI file structure")

        raw_address = os.getenv("CONTRACT_ADDRESS", "0x0e2d6dad6b81b1b47cff097686c719e444045d6f")
        contract_address = Web3.to_checksum_address(raw_address.strip())
        contract = w3.eth.contract(address=contract_address, abi=contract_abi)

        code = w3.eth.get_code(contract_address)
        if code == b'':
            logger.warning(f" No contract found at {contract_address}")
        else:
            logger.info(" Contract code detected on-chain.")

        accounts = w3.eth.accounts
        admin_account = accounts[0] if accounts else None
        logger.info(f"Admin account: {admin_account}")

    except FileNotFoundError:
        logger.error(" voting_abi.json not found")
        contract = None
        admin_account = None
    except Exception as e:
        logger.error(f" Error loading contract: {e}")
        contract = None
        admin_account = None


#  Login Required
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            flash("You need to log in first.", "danger")
            return redirect(url_for("login"))
        return f(*args, **kwargs)

    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Unauthorized access! Admin privileges required.", "danger")
            return redirect(url_for("login"))
        return f(*args, **kwargs)

    return decorated


# NEW: Check if election is active (has votes)
def is_election_active():
    """Check if the election has started (has at least one vote)"""
    status = election_status_col.find_one()
    if status:
        return status.get("is_active", False)
    return votes_col.count_documents({}) > 0


# Check if voting is active
def is_voting_active():
    schedule = voting_schedule_col.find_one()
    if not schedule:
        return False

    now = datetime.now()
    voting_date = schedule['voting_date']

    start_datetime = datetime.combine(
        voting_date.date() if isinstance(voting_date, datetime) else voting_date,
        datetime.strptime(schedule['start_time'], '%H:%M').time()
    )
    end_datetime = datetime.combine(
        voting_date.date() if isinstance(voting_date, datetime) else voting_date,
        datetime.strptime(schedule['end_time'], '%H:%M').time()
    )

    return start_datetime <= now <= end_datetime


def get_unused_ganache_account():
    """Get an unused Ethereum account from Ganache"""
    if not w3.is_connected():
        return None

    used = {v.get("eth_address", "").lower() for v in voters_col.find({}, {"eth_address": 1})}

    for acc in w3.eth.accounts:
        if admin_account and acc.lower() == admin_account.lower():
            continue
        if acc.lower() not in used:
            return acc
    return None


# Database migration function to fix old votes
def migrate_old_votes():
    """Add position field to old votes that don't have it"""
    votes_without_position = votes_col.find({"position": {"$exists": False}})
    updated_count = 0

    for vote in votes_without_position:
        candidate_id = vote.get("candidate_id")
        if not candidate_id:
            continue

        try:
            candidate = candidates_col.find_one({"_id": ObjectId(candidate_id)})
            if candidate and "position" in candidate:
                votes_col.update_one(
                    {"_id": vote["_id"]},
                    {"$set": {"position": candidate["position"]}}
                )
                updated_count += 1
                logger.info(f"Updated vote {vote['_id']} with position: {candidate['position']}")
        except:
            try:
                if contract:
                    c = contract.functions.getCandidate(int(candidate_id)).call()
                    position = c[2]
                    votes_col.update_one(
                        {"_id": vote["_id"]},
                        {"$set": {"position": position}}
                    )
                    updated_count += 1
                    logger.info(f"Updated vote {vote['_id']} with position from blockchain: {position}")
            except Exception as e:
                logger.warning(f"Could not update vote {vote['_id']}: {e}")

    if updated_count > 0:
        logger.info(f"Migration complete: Updated {updated_count} votes with position field")
    return updated_count


def has_voted_for_position(id_number, position):
    """Check if voter has already cast a vote for the given position"""
    return votes_col.find_one({
        "id_number": id_number,
        "position": position
    }) is not None


def get_voted_positions(id_number):
    """Get list of positions the voter has already voted for"""
    voted = votes_col.find({"id_number": id_number}, {"position": 1, "candidate_id": 1})
    positions = []

    for v in voted:
        if "position" in v and v["position"]:
            positions.append(v["position"])
        else:
            candidate_id = v.get("candidate_id")
            if candidate_id:
                try:
                    candidate = candidates_col.find_one({"_id": ObjectId(candidate_id)})
                    if candidate:
                        positions.append(candidate["position"])
                        votes_col.update_one(
                            {"_id": v["_id"]},
                            {"$set": {"position": candidate["position"]}}
                        )
                except:
                    try:
                        if contract:
                            c = contract.functions.getCandidate(int(candidate_id)).call()
                            position = c[2]
                            positions.append(position)
                            votes_col.update_one(
                                {"_id": v["_id"]},
                                {"$set": {"position": position}}
                            )
                    except:
                        pass

    return list(set(positions))



def verify_and_update_eth_address(voter_id_number):
    """
    Verify if voter's blockchain address is valid.
    If not (e.g., after Ganache restart), assign a new one.
    """
    if not w3.is_connected():
        logger.warning("Blockchain not connected, cannot verify address")
        return None

    voter = voters_col.find_one({"id_number": voter_id_number})
    if not voter:
        return None

    current_address = voter.get("eth_address")

    # Check if address is still valid in Ganache
    if current_address:
        try:
            # Try to get balance - if this fails, address is invalid
            balance = w3.eth.get_balance(current_address)
            logger.info(f"Address {current_address} is valid (balance: {balance})")
            return current_address
        except Exception as e:
            logger.warning(f"Address {current_address} is invalid: {e}")

    # Address is invalid or doesn't exist - assign new one
    new_address = get_unused_ganache_account()

    if new_address:
        voters_col.update_one(
            {"id_number": voter_id_number},
            {"$set": {"eth_address": new_address}}
        )
        logger.info(f"Assigned new address to voter {voter_id_number}: {new_address}")
        return new_address
    else:
        logger.error(f"No available Ganache accounts for voter {voter_id_number}")
        return None


@app.route("/")
def index():
    schedule = voting_schedule_col.find_one()
    return render_template("index.html", schedule=schedule)


@app.route("/how_to_vote")
def how_to_vote():
    return render_template("how_to_vote.html")


@app.route("/register_admin", methods=["GET", "POST"])
def register_admin():
    """Register the first admin only - others must be added by existing admin"""
    existing_admin_count = users_col.count_documents({"role": "admin"})

    if existing_admin_count > 0:
        flash("Admin registration is closed. Please contact an existing admin to add you.", "warning")
        return redirect(url_for("login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        id_number = request.form.get("id_number", "").strip()
        password = request.form.get("password", "")

        if not name or not id_number or not password:
            flash("All fields are required.", "danger")
            return redirect(url_for("register_admin"))

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(url_for("register_admin"))

        users_col.insert_one({
            "name": name,
            "id_number": id_number,
            "password": generate_password_hash(password),
            "role": "admin",
            "is_primary": True,
            "created_at": datetime.now()
        })

        logger.info(f"Primary admin registered: {name}")
        flash("Primary admin registered successfully! You can now add other admins.", "success")
        return redirect(url_for("login"))

    return render_template("register_admin.html")


@app.route("/register_voter", methods=["GET", "POST"])
def register_voter():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        id_number = request.form.get("id_number", "").strip()
        password = request.form.get("password", "")
        county = request.form.get("county", "").strip()
        constituency = request.form.get("constituency", "").strip()
        ward = request.form.get("ward", "").strip()

        if not all([name, id_number, password, county, constituency, ward]):
            flash("All fields are required.", "danger")
            return redirect(url_for("register_voter"))

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(url_for("register_voter"))

        if users_col.find_one({"id_number": id_number}) or voters_col.find_one({"id_number": id_number}):
            flash("A user with that ID number already exists.", "danger")
            return redirect(url_for("register_voter"))

        eth_address = get_unused_ganache_account() if w3.is_connected() else None

        voters_col.insert_one({
            "name": name,
            "id_number": id_number,
            "password": generate_password_hash(password),
            "county": county,
            "constituency": constituency,
            "ward": ward,
            "role": "voter",
            "eth_address": eth_address,
            "has_voted": False,
            "created_at": datetime.now()
        })

        logger.info(f"Voter registered: {name} ({id_number})")

        if eth_address:
            flash(f"Voter registered! Blockchain address: {eth_address}", "success")
        else:
            flash("Voter registered (no blockchain address assigned).", "info")

        return redirect(url_for("login"))

    return render_template("register_voter.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        id_number = request.form.get("id_number", "").strip()
        password = request.form.get("password", "")

        if not id_number or not password:
            flash("Please provide both ID number and password.", "danger")
            return redirect(url_for("login"))

        user = users_col.find_one({"id_number": id_number}) or voters_col.find_one({"id_number": id_number})

        if user and check_password_hash(user["password"], password):
            session.clear()
            user_name = user.get("name") or user.get("username", "User")

            session.update({
                "user": user_name,
                "id_number": user["id_number"],
                "role": user["role"],
            })

            if user["role"] == "voter":
                # NEW: Verify and update blockchain address if needed
                eth_address = verify_and_update_eth_address(id_number)

                if eth_address:
                    flash(f"Blockchain address verified: {eth_address[:10]}...", "info")
                else:
                    flash("Warning: No blockchain address assigned. Contact admin.", "warning")

                session.update({
                    "county": user.get("county"),
                    "constituency": user.get("constituency"),
                    "ward": user.get("ward"),
                    "eth_address": eth_address
                })
                logger.info(f"Voter logged in: {user_name}")
                return redirect(url_for("voter_dashboard"))
            else:
                logger.info(f"Admin logged in: {user_name}")
                return redirect(url_for("admin_dashboard"))

        flash("Invalid ID number or password!", "danger")

    return render_template("login.html")


@app.route("/admin_dashboard")
@login_required
@admin_required
def admin_dashboard():
    total_voters = voters_col.count_documents({})
    total_candidates = candidates_col.count_documents({})
    total_votes = votes_col.count_documents({})
    schedule = voting_schedule_col.find_one()

    return render_template(
        "admin_dashboard.html",
        total_voters=total_voters,
        total_candidates=total_candidates,
        total_votes=total_votes,
        schedule=schedule
    )


@app.route("/set_voting_schedule", methods=["GET", "POST"])
@login_required
@admin_required
def set_voting_schedule():
    if request.method == "POST":
        voting_date = request.form.get("voting_date")
        start_time = request.form.get("start_time")
        end_time = request.form.get("end_time")

        if not all([voting_date, start_time, end_time]):
            flash("All fields are required.", "danger")
            return redirect(url_for("set_voting_schedule"))

        try:
            date_obj = datetime.strptime(voting_date, '%Y-%m-%d')
            start_obj = datetime.strptime(start_time, '%H:%M').time()
            end_obj = datetime.strptime(end_time, '%H:%M').time()

            if end_obj <= start_obj:
                flash("End time must be after start time.", "danger")
                return redirect(url_for("set_voting_schedule"))

            voting_schedule_col.update_one(
                {},
                {
                    "$set": {
                        "voting_date": date_obj,
                        "start_time": start_time,
                        "end_time": end_time,
                        "updated_by": session.get("user"),
                        "updated_at": datetime.now()
                    }
                },
                upsert=True
            )

            logger.info(f"Voting schedule set: {voting_date} {start_time}-{end_time}")
            flash("Voting schedule set successfully!", "success")
            return redirect(url_for("admin_dashboard"))

        except ValueError as e:
            flash(f"Invalid date or time format: {e}", "danger")
            return redirect(url_for("set_voting_schedule"))

    schedule = voting_schedule_col.find_one()
    return render_template("set_voting_schedule.html", schedule=schedule)


@app.route("/add_candidate", methods=["GET", "POST"])
@login_required
@admin_required
def add_candidate():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        position = request.form.get("position", "").strip()
        county = request.form.get("county", "").strip()
        constituency = request.form.get("constituency", "").strip()
        ward = request.form.get("ward", "").strip()

        if not name or not position or not county:
            flash("Name, position, and county are required.", "danger")
            return redirect(url_for("add_candidate"))

        existing = candidates_col.find_one({
            "name": name,
            "position": position,
            "county": county
        })

        if existing:
            flash("This candidate already exists.", "warning")
            return redirect(url_for("add_candidate"))

        candidates_col.insert_one({
            "name": name,
            "position": position,
            "county": county,
            "constituency": constituency or "",
            "ward": ward or "",
            "created_at": datetime.now()
        })

        if contract and admin_account:
            try:
                tx = contract.functions.addCandidate(
                    name, position, county, constituency or "", ward or ""
                ).transact({"from": admin_account})

                receipt = w3.eth.wait_for_transaction_receipt(tx)
                logger.info(f"Candidate added to blockchain: {name} (tx: {tx.hex()})")
                flash(f"Candidate '{name}' added to blockchain and database.", "success")
            except Exception as e:
                logger.error(f"Blockchain error: {e}")
                flash(f"Candidate saved in database (blockchain error: {str(e)})", "warning")
        else:
            flash(f"Candidate '{name}' saved in database (blockchain offline).", "info")

        return redirect(url_for("list_candidates"))

    return render_template("add_candidate.html")


@app.route("/list_candidates")
@login_required
@admin_required
def list_candidates():
    candidates = list(candidates_col.find().sort("created_at", -1))
    return render_template("list_candidates.html", candidates=candidates)


@app.route("/delete_candidate/<candidate_id>", methods=["POST"])
@login_required
@admin_required
def delete_candidate(candidate_id):
    try:
        result = candidates_col.delete_one({"_id": ObjectId(candidate_id)})
        if result.deleted_count > 0:
            logger.info(f"Candidate deleted: {candidate_id}")
            flash("Candidate deleted successfully!", "success")
        else:
            flash("Candidate not found.", "warning")
    except Exception as e:
        logger.error(f"Error deleting candidate: {e}")
        flash(f"Error deleting candidate: {e}", "danger")

    return redirect(url_for("list_candidates"))


@app.route("/add_admin", methods=["GET", "POST"])
@login_required
@admin_required
def add_admin():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        id_number = request.form.get("id_number", "").strip()
        password = request.form.get("password", "")

        if not name or not id_number or not password:
            flash("All fields are required.", "warning")
            return redirect(url_for("add_admin"))

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(url_for("add_admin"))

        existing_admin = users_col.find_one({"id_number": id_number})

        if existing_admin:
            flash("Admin with that ID number already exists!", "danger")
            return redirect(url_for("add_admin"))

        users_col.insert_one({
            "name": name,
            "id_number": id_number,
            "password": generate_password_hash(password),
            "role": "admin",
            "is_primary": False,
            "added_by": session.get("user"),
            "created_at": datetime.now()
        })

        logger.info(f"New admin added by {session.get('user')}: {name}")
        flash("New admin added successfully!", "success")
        return redirect(url_for("list_admins"))

    return render_template("add_admin.html")


@app.route("/list_admins")
@login_required
@admin_required
def list_admins():
    admins = list(users_col.find({"role": "admin"}).sort("created_at", -1))
    return render_template("list_admins.html", admins=admins)


@app.route("/delete_admin/<id>", methods=["POST"])
@login_required
@admin_required
def delete_admin(id):
    try:
        admin_to_delete = users_col.find_one({"_id": ObjectId(id)})

        if admin_to_delete and admin_to_delete["id_number"] == session.get("id_number"):
            flash("You cannot delete your own admin account!", "danger")
            return redirect(url_for("list_admins"))

        result = users_col.delete_one({"_id": ObjectId(id)})

        if result.deleted_count > 0:
            logger.info(f"Admin deleted: {id}")
            flash("Admin deleted successfully!", "success")
        else:
            flash("Admin not found.", "warning")

    except Exception as e:
        logger.error(f"Error deleting admin: {e}")
        flash(f"Error deleting admin: {e}", "danger")

    return redirect(url_for("list_admins"))


@app.route("/reset_election", methods=["GET", "POST"])
@login_required
@admin_required
def reset_election():
    """Reset the entire election system for a new election"""
    if request.method == "POST":
        confirm = request.form.get("confirm", "").strip()

        if confirm != "RESET ELECTION":
            flash("Invalid confirmation text. Election reset cancelled.", "danger")
            return redirect(url_for("reset_election"))

        try:
            # Count current data
            votes_count = votes_col.count_documents({})
            voters_count = voters_col.count_documents({"has_voted": True})

            # Delete all votes
            votes_col.delete_many({})

            # Reset all voters' voting status
            voters_col.update_many(
                {},
                {
                    "$set": {"has_voted": False},
                    "$unset": {"voted_at": ""}
                }
            )

            # NEW: Mark election as inactive (no results to show)
            election_status_col.update_one(
                {},
                {
                    "$set": {
                        "is_active": False,
                        "reset_by": session.get("user"),
                        "reset_at": datetime.now()
                    }
                },
                upsert=True
            )

            # Log the reset
            logger.info(
                f"Election reset by {session.get('user')}: {votes_count} votes deleted, {voters_count} voters reset")

            flash(
                f"Election reset successfully! Deleted {votes_count} votes and reset {voters_count} voters. Results cleared.",
                "success")
            return redirect(url_for("admin_dashboard"))

        except Exception as e:
            logger.error(f"Error resetting election: {e}")
            flash(f"Error resetting election: {e}", "danger")
            return redirect(url_for("reset_election"))

    # GET request - show confirmation page
    total_votes = votes_col.count_documents({})
    total_voters_voted = voters_col.count_documents({"has_voted": True})
    total_candidates = candidates_col.count_documents({})

    return render_template(
        "reset_election.html",
        total_votes=total_votes,
        total_voters_voted=total_voters_voted,
        total_candidates=total_candidates
    )


@app.route("/manage_voters", methods=["GET", "POST"])
@login_required
@admin_required
def manage_voters():
    if request.method == "POST":
        id_number = request.form.get("id_number", "").strip()
        county = request.form.get("county", "").strip()
        constituency = request.form.get("constituency", "").strip()
        ward = request.form.get("ward", "").strip()

        if not all([id_number, county, constituency, ward]):
            flash("All location fields are required.", "danger")
            return redirect(url_for("manage_voters"))

        voter = voters_col.find_one({"id_number": id_number})

        if not voter:
            flash("Voter not found.", "danger")
            return redirect(url_for("manage_voters"))

        voters_col.update_one(
            {"id_number": id_number},
            {"$set": {
                "pending_update": {
                    "county": county,
                    "constituency": constituency,
                    "ward": ward,
                    "timestamp": datetime.now(),
                    "admin": session.get("user")
                }
            }}
        )

        logger.info(f"Update request sent for voter: {id_number}")
        voter_name = voter.get("name") or voter.get("username", "Voter")
        flash(f"Update request sent to voter {voter_name} for confirmation.", "info")
        return redirect(url_for("manage_voters"))

    counties = {
        "Nairobi": {
            "Westlands": ["Kangemi", "Kitisuru", "Parklands"],
            "Langata": ["Karen", "Nairobi West", "South C"],
            "Embakasi East": ["Upper Savanna", "Lower Savanna", "Mihango"],
            "Kasarani": ["Clay City", "Mwiki", "Njiru"],
            "Dagoretti North": ["Kilimani", "Kileleshwa", "Kabiro"]
        },
        "Kiambu": {
            "Thika Town": ["Township", "Hospital", "Kamenu"],
            "Juja": ["Kalimoni", "Murera", "Theta"],
            "Ruiru": ["Githurai", "Biashara", "Mwihoko"],
            "Kiambaa": ["Karuri", "Muchatha", "Ndenderu"],
            "Gatundu South": ["Kiamwangi", "Ndarugu", "Ngenda"]
        }
    }

    voters = list(voters_col.find().sort("created_at", -1))
    return render_template("manage_voters.html", voters=voters, counties=counties)


@app.route("/vote", methods=["GET", "POST"])
@login_required
def vote():
    if session.get("role") != "voter":
        flash("Unauthorized! Only voters can access this page.", "danger")
        return redirect(url_for("login"))

    if not is_voting_active():
        flash("Voting is not currently active. Please check the voting schedule.", "warning")
        return redirect(url_for("voter_dashboard"))

    eth_address = session.get("eth_address")
    county = session.get("county")
    constituency = session.get("constituency")
    ward = session.get("ward")
    id_number = session.get("id_number")

    voted_positions = get_voted_positions(id_number)
    candidates_by_position = {}

    if contract:
        try:
            try:
                total = contract.functions.getCandidatesCount().call()
            except:
                total = contract.functions.candidatesCount().call()

            for i in range(1, total + 1):
                c = contract.functions.getCandidate(i).call()
                cid, name, pos, cty, con, wrd, votes = c[0], c[1], c[2], c[3], c[4], c[5], c[6]

                county_match = (cty == "" or cty == county)
                constituency_match = (con == "" or con is None or con == constituency)
                ward_match = (wrd == "" or wrd is None or wrd == ward)

                if county_match and constituency_match and ward_match:
                    if pos not in candidates_by_position:
                        candidates_by_position[pos] = []

                    candidates_by_position[pos].append({
                        "id": str(cid),
                        "name": name,
                        "position": pos,
                        "county": cty,
                        "constituency": con,
                        "ward": wrd,
                        "votes": votes
                    })
        except Exception as e:
            logger.error(f"Error reading blockchain candidates: {e}")

    if not candidates_by_position:
        flash("Loading candidates from database (blockchain offline).", "info")
        for c in candidates_col.find({"county": county}):
            constituency_match = not c.get("constituency") or c.get("constituency") == constituency
            ward_match = not c.get("ward") or c.get("ward") == ward

            if constituency_match and ward_match:
                pos = c["position"]
                if pos not in candidates_by_position:
                    candidates_by_position[pos] = []

                candidates_by_position[pos].append({
                    "id": str(c["_id"]),
                    "name": c["name"],
                    "position": c["position"],
                    "county": c["county"],
                    "constituency": c.get("constituency", ""),
                    "ward": c.get("ward", "")
                })

    if request.method == "POST":
        candidate_id = request.form.get("candidate_id", "").strip()
        position = request.form.get("position", "").strip()

        if not candidate_id or not position:
            flash("No candidate or position selected!", "danger")
            return redirect(url_for("vote"))

        if has_voted_for_position(id_number, position):
            flash(f"You have already voted for {position}!", "warning")
            return redirect(url_for("vote"))

        tx_hash = None
        if contract and eth_address:
            try:
                cid = int(candidate_id)
                tx_hash = contract.functions.vote(cid).transact({"from": eth_address})
                receipt = w3.eth.wait_for_transaction_receipt(tx_hash)

                logger.info(f"Vote recorded on blockchain: {session['user']} -> Candidate {cid} ({position})")

                votes_col.insert_one({
                    "name": session["user"],
                    "id_number": id_number,
                    "candidate_id": candidate_id,
                    "position": position,
                    "eth_address": eth_address,
                    "tx_hash": tx_hash.hex(),
                    "status": "blockchain",
                    "timestamp": datetime.now()
                })

                # NEW: Mark election as active when first vote is cast
                election_status_col.update_one(
                    {},
                    {"$set": {"is_active": True, "first_vote_at": datetime.now()}},
                    upsert=True
                )

                total_positions = len(candidates_by_position)
                voted_count = len(get_voted_positions(id_number))

                if voted_count >= total_positions:
                    voters_col.update_one(
                        {"id_number": id_number},
                        {"$set": {"has_voted": True, "voted_at": datetime.now()}}
                    )

                flash(f"Vote successfully recorded for {position}!", "success")
                return redirect(url_for("vote"))

            except Exception as e:
                logger.error(f"Blockchain voting error: {e}")
                flash(f"Blockchain voting failed: {str(e)}", "danger")
                return redirect(url_for("vote"))

        votes_col.insert_one({
            "name": session["user"],
            "id_number": id_number,
            "candidate_id": candidate_id,
            "position": position,
            "eth_address": eth_address,
            "tx_hash": None,
            "status": "offline",
            "timestamp": datetime.now()
        })

        # NEW: Mark election as active when first vote is cast
        election_status_col.update_one(
            {},
            {"$set": {"is_active": True, "first_vote_at": datetime.now()}},
            upsert=True
        )

        total_positions = len(candidates_by_position)
        voted_count = len(get_voted_positions(id_number))

        if voted_count >= total_positions:
            voters_col.update_one(
                {"id_number": id_number},
                {"$set": {"has_voted": True, "voted_at": datetime.now()}}
            )

        logger.info(f"Vote recorded offline: {session['user']} -> Candidate {candidate_id} ({position})")
        flash(f"Vote recorded for {position} (offline mode).", "warning")
        return redirect(url_for("vote"))

    return render_template(
        "vote.html",
        candidates_by_position=candidates_by_position,
        voted_positions=voted_positions,
        county=county,
        constituency=constituency,
        ward=ward
    )


@app.route("/view_results")
@login_required
def view_results():
    """View results - accessible by both admin and voter, only when election is active"""

    # NEW: Check if election has started (has votes)
    if not is_election_active():
        flash("No election results available yet. Results will appear once voting begins.", "info")
        if session.get("role") == "admin":
            return redirect(url_for("admin_dashboard"))
        else:
            return redirect(url_for("voter_dashboard"))

    results_by_county = {}

    if contract:
        try:
            try:
                total = contract.functions.getCandidatesCount().call()
            except:
                total = contract.functions.candidatesCount().call()

            for i in range(1, total + 1):
                c = contract.functions.getCandidate(i).call()
                county = c[3]
                position = c[2]
                votes = c[6]

                # NEW: Only include candidates with votes > 0
                if votes == 0:
                    continue

                if county not in results_by_county:
                    results_by_county[county] = {}
                if position not in results_by_county[county]:
                    results_by_county[county][position] = []

                results_by_county[county][position].append({
                    "candidate_name": c[1],
                    "position": c[2],
                    "county": c[3],
                    "constituency": c[4],
                    "ward": c[5],
                    "votes": votes
                })
        except Exception as e:
            logger.error(f"Blockchain result error: {e}")
            flash("Blockchain results unavailable, showing database results.", "warning")

    if not results_by_county:
        for c in candidates_col.find():
            votes_count = votes_col.count_documents({"candidate_id": str(c["_id"])})

            # NEW: Only include candidates with votes > 0
            if votes_count == 0:
                continue

            county = c["county"]
            position = c["position"]

            if county not in results_by_county:
                results_by_county[county] = {}
            if position not in results_by_county[county]:
                results_by_county[county][position] = []

            results_by_county[county][position].append({
                "candidate_name": c["name"],
                "position": c["position"],
                "county": c["county"],
                "constituency": c.get("constituency", ""),
                "ward": c.get("ward", ""),
                "votes": votes_count
            })

    # NEW: If still no results after checking, show message
    if not results_by_county:
        flash("No votes have been cast yet. Results will appear once voting begins.", "info")
        if session.get("role") == "admin":
            return redirect(url_for("admin_dashboard"))
        else:
            return redirect(url_for("voter_dashboard"))

    # Sort candidates within each position by votes
    for county in results_by_county:
        for position in results_by_county[county]:
            results_by_county[county][position].sort(key=lambda x: x["votes"], reverse=True)

    return render_template("view_results.html", results_by_county=results_by_county)


@app.route("/voter_dashboard")
@login_required
def voter_dashboard():
    if session.get("role") != "voter":
        flash("Unauthorized access!", "danger")
        return redirect(url_for("login"))

    id_number = session.get("id_number")
    voter = voters_col.find_one({"id_number": id_number})

    if not voter:
        flash("Voter record not found!", "danger")
        return redirect(url_for("logout"))

    pending_update = voter.get("pending_update")
    schedule = voting_schedule_col.find_one()
    voting_active = is_voting_active()

    voted_positions = get_voted_positions(id_number)
    total_positions = candidates_col.distinct("position", {"county": voter["county"]})

    return render_template(
        "voter_dashboard.html",
        voter=voter,
        pending_update=pending_update,
        schedule=schedule,
        voting_active=voting_active,
        voted_positions=voted_positions,
        total_positions=len(total_positions)
    )


@app.route("/confirm_update", methods=["POST"])
@login_required
def confirm_update():
    id_number = request.form.get("id_number", "").strip()

    if id_number != session.get("id_number"):
        flash("Unauthorized action!", "danger")
        return redirect(url_for("voter_dashboard"))

    voter = voters_col.find_one({"id_number": id_number})

    if voter and "pending_update" in voter:
        update_data = voter["pending_update"]

        voters_col.update_one(
            {"id_number": id_number},
            {
                "$set": {
                    "county": update_data["county"],
                    "constituency": update_data["constituency"],
                    "ward": update_data["ward"],
                    "updated_at": datetime.now()
                },
                "$unset": {"pending_update": ""}
            }
        )

        session.update({
            "county": update_data["county"],
            "constituency": update_data["constituency"],
            "ward": update_data["ward"]
        })

        logger.info(f"Voter location updated: {id_number}")
        flash("Your voter details have been successfully updated!", "success")
    else:
        flash("No pending update found.", "warning")

    return redirect(url_for("voter_dashboard"))


@app.route("/decline_update", methods=["POST"])
@login_required
def decline_update():
    id_number = request.form.get("id_number", "").strip()

    if id_number != session.get("id_number"):
        flash("Unauthorized action!", "danger")
        return redirect(url_for("voter_dashboard"))

    voters_col.update_one(
        {"id_number": id_number},
        {"$unset": {"pending_update": ""}}
    )

    logger.info(f"Voter declined update: {id_number}")
    flash("You have declined the update request.", "info")
    return redirect(url_for("voter_dashboard"))


@app.route("/logout")
def logout():
    user = session.get("user", "Unknown")
    session.clear()
    logger.info(f"User logged out: {user}")
    flash("You have been logged out successfully.", "info")
    return redirect(url_for("login"))


@app.errorhandler(404)
def not_found(e):
    return render_template("404.html"), 404


@app.errorhandler(500)
def internal_error(e):
    logger.error(f"Internal server error: {e}")
    return render_template("500.html"), 500


if __name__ == "__main__":
    # Run database migration on startup to fix old votes
    try:
        logger.info("Running database migration for old votes...")
        migrate_old_votes()
    except Exception as e:
        logger.warning(f"Migration warning: {e}")

    app.run(debug=True, host="0.0.0.0", port=5000)