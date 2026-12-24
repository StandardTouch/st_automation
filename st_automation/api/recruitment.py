import frappe
from frappe.utils import (
	now_datetime, add_to_date, get_datetime, format_datetime,
	get_url, getdate, nowdate, cint
)
import html
import json
from datetime import datetime, timedelta
from frappe.rate_limiter import rate_limit
from st_automation.api.pipeline_stage import (
	derive_stage, comm_state, interview_feedback_needed, ALL_STAGE_IDS
)
from st_automation.api.utils import (
	success_response, error_response, generate_secure_token,
	get_site_booking_url, ensure_custom_fields_exist, safe_int,
	split_datetime, combine_date_time, get_hr_manager_emails
)


@frappe.whitelist()
def get_recruitment_overview():
	"""Returns overview metrics for the Recruitment Dashboard."""
	try:
		# Counts come from the derived Kanban stages: the old raw-status counts used
		# values the app never writes ("Shortlisted", "Interview Scheduled", ...).
		board = (get_pipeline().get("data") or {}).get("board") or {}
		n = lambda *ids: sum(len(board.get(i) or []) for i in ids)
		total_applicants = frappe.db.count("Job Applicant")
		open_applicants = n("applied")
		shortlisted = n("shortlisted")
		interviews_scheduled = n("interview_scheduled")
		decisions_pending = n("interview_completed")
		selected = n("selected", "offer_sent", "offer_accepted", "hired")
		active_jobs = frappe.db.count("Job Opening", {"status": "Open"})

		# Upcoming interviews
		interviews = frappe.get_all(
			"Interview",
			fields=["name", "job_applicant", "job_opening", "scheduled_on", "status"],
			filters={"status": ["in", ["Scheduled", "Pending"]]},
			order_by="scheduled_on asc",
			limit=5
		)

		for item in interviews:
			if item.get("job_applicant"):
				item["applicant_name"] = frappe.db.get_value("Job Applicant", item["job_applicant"], "applicant_name")

		return success_response({
			"total_applicants": total_applicants,
			"open_applicants": open_applicants,
			"shortlisted": shortlisted,
			"interviews_scheduled": interviews_scheduled,
			"decisions_pending": decisions_pending,
			"selected": selected,
			"active_jobs": active_jobs,
			"upcoming_interviews": interviews
		})
	except Exception as e:
		return error_response("Error loading recruitment overview", e)


@frappe.whitelist()
def get_pipeline(job_opening=None, search=None, company=None):
	"""
	Returns all applicants organized by workflow stages for the Kanban pipeline.
	"""
	try:
		filters = {}
		or_filters = None
		specific_job = job_opening if (job_opening and job_opening != "all") else None

		# Job Applicant has no `company` field of its own — a candidate's
		# company is implied by which Job Opening they applied to. The
		# company selector in the topbar was previously wired to state but
		# never actually passed to this call, so switching companies never
		# changed anything shown here.
		empty_stages = {
			"stages": {"Open": [], "Replied": [], "Accepted": [], "Hold": [], "Rejected": []},
			"board": {sid: [] for sid in ALL_STAGE_IDS},
			"counts": {sid: 0 for sid in ALL_STAGE_IDS},
			"truncated": False,
			"limit": PIPELINE_LIMIT,
		}
		if company:
			company_job_titles = frappe.get_all(
				"Job Opening", filters={"company": company}, pluck="name"
			)
			if specific_job and specific_job not in company_job_titles:
				# The selected job opening doesn't belong to the selected
				# company — nothing can match both, rather than silently
				# ignoring one of the two filters.
				return success_response(empty_stages)
			if not company_job_titles:
				return success_response(empty_stages)
			if specific_job:
				filters["job_title"] = specific_job
			else:
				# Include candidates with no job opening yet, so they do not
				# vanish from the pipeline when a company is selected.
				or_filters = [["job_title", "in", company_job_titles], ["job_title", "is", "not set"]]
		elif specific_job:
			filters["job_title"] = specific_job

		# Search in SQL, before the LIMIT: filtering afterwards missed matches that
		# sat beyond the first PIPELINE_LIMIT rows.
		if search:
			like = f"%{search.strip()}%"
			job_ids = frappe.get_all("Job Opening", filters={"job_title": ["like", like]}, pluck="name")
			or_search = [["applicant_name", "like", like], ["email_id", "like", like], ["job_title", "like", like]]
			if job_ids:
				or_search.append(["job_title", "in", job_ids])
			matched = frappe.get_all("Job Applicant", or_filters=or_search, pluck="name", limit=PIPELINE_LIMIT + 1)
			if not matched:
				return success_response(empty_stages)
			filters["name"] = ["in", matched]

		applicants = frappe.get_all(
			"Job Applicant",
			fields=[
				"name", "applicant_name", "email_id", "phone_number",
				"job_title", "status", "creation", "resume_attachment",
				"booking_token", "booking_token_expiry", "talent_pool_tag",
				"interview_rating_summary", "booked_slot_time",
			] + [f for f in ("benched_from_stage", "reconsidered_from", "signed_contract") if frappe.db.has_column("Job Applicant", f)],  # added by migrate
			filters=filters,
			or_filters=or_filters,
			order_by="creation desc",
			limit=PIPELINE_LIMIT + 1
		)
		# Never drop candidates silently: report when the board is capped.
		truncated = len(applicants) > PIPELINE_LIMIT
		applicants = applicants[:PIPELINE_LIMIT]

		# Human-readable job title (job_title holds the Job Opening ID).
		_titles = {j.name: j.job_title for j in frappe.get_all("Job Opening", fields=["name", "job_title"])}
		for a in applicants:
			a["job_opening_title"] = _titles.get(a.job_title) or a.job_title

		# One batched lookup instead of a per-row query — lets the frontend
		# hide "Onboard as Employee" once it's already been done (it was
		# showing every time regardless, so re-clicking just threw "Employee
		# EMP-XXXXXX already exists with this email" instead of the button
		# simply not being offered again).
		employee_by_email = {
			e.personal_email: e.name
			for e in frappe.get_all("Employee", filters={"personal_email": ["is", "set"]}, fields=["name", "personal_email"])
		}

		# Normalize pipeline stages to standard ERPNext statuses
		stages = {
			"Open": [],
			"Replied": [],
			"Accepted": [],
			"Hold": [],
			"Rejected": []
		}

		# Rejection reasons live in the "Hiring Decision: REJECTED" comment.
		rejected_ids = [a.name for a in applicants if (a.get("status") or "") == "Rejected"]
		rejection_reasons = {}
		if rejected_ids:
			for c in frappe.get_all(
				"Comment",
				filters={
					"reference_doctype": "Job Applicant",
					"reference_name": ["in", rejected_ids],
					"comment_type": "Comment",
					"content": ["like", "%Hiring Decision: REJECTED%"],
				},
				fields=["reference_name", "content"],
				order_by="creation asc",
			):
				text = frappe.utils.strip_html(c.content or "")
				reason = text.split("Reason:", 1)[1].strip() if "Reason:" in text else ""
				rejection_reasons[c.reference_name] = reason

		facts = _pipeline_facts(applicants)
		board = {sid: [] for sid in ALL_STAGE_IDS}
		now_dt = now_datetime()

		for app in applicants:
			app["rejection_reason"] = rejection_reasons.get(app.name, "")
			raw_status = (app.get("status") or "Open").strip()
			booking_token = app.get("booking_token")
			talent_pool = app.get("talent_pool_tag")

			target_stage = "Open"
			if raw_status in ["Open", "Applied"]:
				target_stage = "Open"
			elif raw_status in ["Replied", "Shortlisted", "Awaiting Slot Booking", "Interview Scheduled", "Scheduled", "Interview Completed", "Under Review"]:
				target_stage = "Replied"
			elif raw_status in ["Accepted", "Selected"]:
				target_stage = "Accepted"
			elif raw_status in ["Hold", "On Bench", "Talent Pool"] or talent_pool == "On Bench":
				target_stage = "Hold"
			elif raw_status in ["Rejected"]:
				target_stage = "Rejected"
			else:
				target_stage = "Open"

			app["stage"] = target_stage
			f = facts.get(app.name) or {}
			is_benched = raw_status in ("Hold", "On Bench", "Talent Pool") or talent_pool == "On Bench"
			app["employee"] = f.get("employee") or (None if is_benched else employee_by_email.get(app.get("email_id")))
			stages[target_stage].append(app)

			# New Kanban stage, derived from the real records (see pipeline_stage.py).
			expiry = app.get("booking_token_expiry")
			offer_fact = f.get("offer")
			if offer_fact:
				offer_fact = dict(offer_fact, signed_contract=app.get("signed_contract"))
			pstage, badges = derive_stage({
				"status": raw_status,
				"talent_pool_tag": talent_pool,
				"employee": app["employee"],
				"offer": offer_fact,
				"selected_decision": f.get("selected_decision"),
				"interviews": f.get("interviews") or [],
				"booking_token": booking_token,
				"token_expired": bool(expiry and get_datetime(expiry) < now_dt),
				"now": now_dt,
			})
			app["pipeline_stage"] = pstage
			app["pipeline_badges"] = [{"label": l, "tone": t} for l, t in badges]
			app["offer"] = offer_fact
			ivs = f.get("interviews") or []
			need = sum(interview_feedback_needed(i.get("assigned")) for i in ivs)
			have = sum(min(i.get("feedback") or 0, interview_feedback_needed(i.get("assigned"))) for i in ivs)
			upcoming = [i["when"] for i in ivs if i.get("when")]
			app["interview_summary"] = {
				"count": len(ivs),
				"feedback_have": have,
				"feedback_need": need,
				"next_time": str(min(upcoming)) if upcoming else None,
			}
			board[pstage].append(app)

		_name_the_rejecter(board.get("rejected") or [])

		return success_response({
			"stages": stages,
			"board": board,
			"counts": {sid: len(items) for sid, items in board.items()},
			"truncated": truncated,
			"limit": PIPELINE_LIMIT,
			"total_count": len(applicants)
		})
	except Exception as e:
		return error_response("Error loading recruitment pipeline", e)


PIPELINE_LIMIT = 1000


def _pipeline_facts(applicants):
	"""Batch-load the records that decide each candidate's Kanban stage.

	Returns {applicant_name: {"interviews": [...], "offer": {...}|None,
	"employee": str|None, "selected_decision": bool}}. Uses a handful of queries for
	the whole board (no per-candidate queries).
	"""
	names = [a.name for a in applicants]
	facts = {n: {"interviews": [], "offer": None, "employee": None, "selected_decision": False} for n in names}
	if not names:
		return facts

	# Interviews (non-cancelled), assigned interviewers, and feedback actually given.
	ivs = frappe.get_all(
		"Interview",
		filters={"job_applicant": ["in", names], "docstatus": ["!=", 2]},
		fields=["name", "job_applicant", "scheduled_on", "from_time"],
	)
	iv_names = [i.name for i in ivs]
	assigned, feedback = {}, {}
	if iv_names:
		for d in frappe.get_all("Interview Detail", filters={"parent": ["in", iv_names]}, fields=["parent"]):
			assigned[d.parent] = assigned.get(d.parent, 0) + 1
		# Count distinct interviewers, not raw rows: one person submitting through the
		# emailed link and again in-app used to count twice.
		submitters = {}
		for c in frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Interview", "reference_name": ["in", iv_names], "comment_type": "Comment", "content": ["like", "Feedback from %"]},
			fields=["reference_name", "content"],
		):
			who = c.content.split(":", 1)[0].replace("Feedback from", "").strip().lower()
			submitters.setdefault(c.reference_name, set()).add(who)
		for r in frappe.get_all("Interview Feedback", filters={"interview": ["in", iv_names], "docstatus": ["!=", 2]}, fields=["interview", "interviewer"]):
			submitters.setdefault(r.interview, set()).add((r.interviewer or "").strip().lower())
		feedback = {k: len(v) for k, v in submitters.items()}
	for i in ivs:
		when = None
		if i.scheduled_on:
			ft = i.from_time
			if isinstance(ft, timedelta):
				ft = (datetime.min + ft).time()
			when = datetime.combine(getdate(i.scheduled_on), ft) if ft else datetime.combine(getdate(i.scheduled_on), datetime.min.time())
		facts[i.job_applicant]["interviews"].append({
			"name": i.name,
			"assigned": assigned.get(i.name, 0),
			"feedback": feedback.get(i.name, 0),
			"when": when,
		})

	# Job offers and the verified state of the email to the candidate (Email Queue Recipient).
	email_of = {a.name: (a.get("email_id") or "").strip().lower() for a in applicants}
	offers = frappe.get_all(
		"Job Offer",
		filters={"job_applicant": ["in", names], "docstatus": ["!=", 2]},
		fields=["name", "job_applicant", "status", "applicant_email", "creation"],
		order_by="creation asc",
	)
	offer_by_name = {}
	for o in offers:
		offer_by_name[o.name] = o
		facts[o.job_applicant]["offer"] = {
			"name": o.name,
			"status": o.status,
			"comm_state": "none",
			"sent_to": None,
		}
	if offer_by_name:
		rows = frappe.db.sql(
			"""select q.reference_name as offer, r.recipient, r.status
			from `tabEmail Queue` q join `tabEmail Queue Recipient` r on r.parent = q.name
			where q.reference_doctype = 'Job Offer' and q.reference_name in %(offers)s""",
			{"offers": list(offer_by_name)}, as_dict=True,
		)
		per_offer = {}
		for r in rows:
			o = offer_by_name[r.offer]
			cand = (o.get("applicant_email") or email_of.get(o.job_applicant) or "").strip().lower()
			if (r.recipient or "").strip().lower() == cand:
				per_offer.setdefault(r.offer, []).append(r.status)
		for oname, statuses in per_offer.items():
			o = offer_by_name[oname]
			st = comm_state(statuses)
			facts[o.job_applicant]["offer"]["comm_state"] = st
			if st == "sent":
				facts[o.job_applicant]["offer"]["sent_to"] = o.get("applicant_email") or email_of.get(o.job_applicant)

	# Employees created from this applicant (Employee.job_applicant is the source of truth).
	for e in frappe.get_all("Employee", filters={"job_applicant": ["in", names]}, fields=["name", "job_applicant"]):
		facts[e.job_applicant]["employee"] = e.name

	# Explicit "Selected" decisions recorded as comments (legacy source until a decision field exists).
	for c in frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Job Applicant", "reference_name": ["in", names], "comment_type": "Comment", "content": ["like", "%Hiring Decision: SELECTED%"]},
		fields=["reference_name"],
	):
		facts[c.reference_name]["selected_decision"] = True
	return facts


def _name_the_rejecter(cards):
	"""'Rejected by us' becomes 'Rejected by <name>' where the rejection comment tells who did it.
	One query for the whole column; a card with no such comment keeps the generic label."""
	cards = [c for c in cards if any(b["label"] == "Rejected by us" for b in c.get("pipeline_badges", []))]
	if not cards:
		return
	who = {}
	for c in frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Job Applicant", "reference_name": ["in", [c.name for c in cards]], "comment_type": "Comment", "content": ["like", "%Hiring Decision: REJECTED%"]},
		fields=["reference_name", "owner"], order_by="creation asc",
	):
		who[c.reference_name] = c.owner  # newest wins
	names = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", list(set(who.values()))]}, fields=["name", "full_name"])} if who else {}
	for c in cards:
		owner = who.get(c.name)
		if not owner or owner == "Guest":
			continue
		label = f"Rejected by {names.get(owner) or owner}"
		for b in c["pipeline_badges"]:
			if b["label"] == "Rejected by us":
				b["label"] = label


def _mime_to_preview(raw):
	"""Turn a raw Email Queue message (MIME text) into (subject, html_body, attachment_names).

	The queue stores the whole MIME message; showing it as HTML printed headers and
	base64 parts. Use the HTML part, else the text part escaped, never the raw MIME."""
	from email import message_from_string, policy
	msg = message_from_string(raw or "", policy=policy.default)
	subject = str(msg["Subject"] or "").strip()
	body = msg.get_body(preferencelist=("html", "plain"))
	content = ""
	if body is not None:
		text = body.get_content()
		if body.get_content_subtype() == "html":
			content = text
		else:
			content = frappe.utils.escape_html(text).replace("\n", "<br>")
	names = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
	return subject, content, names


def _queued_attachment_names(raw):
	"""File names for the [{"fid": ...}] attachment list stored on an Email Queue row."""
	try:
		items = json.loads(raw) if raw else []
	except (TypeError, ValueError):
		return []
	names = []
	for it in items if isinstance(items, list) else []:
		fid = it.get("fid") if isinstance(it, dict) else None
		name = frappe.db.get_value("File", fid, "file_name") if fid else None
		if name:
			names.append(name)
	return names


_EMAIL_STYLE = "font-family: Arial, Helvetica, sans-serif; font-size: 14px; line-height: 1.6; color: #222222; max-width: 560px;"


def _plain_to_html(value):
	"""Escape for an email body. Frappe already stores some text HTML-escaped ("&amp;"), so decode first or an "&" shows as "&amp;"."""
	return frappe.utils.escape_html(html.unescape(value or ""))


def _when_text(value):
	"""'Friday, 1 February 2030 at 10:00 AM': unambiguous, unlike 01-02-2030 10:00."""
	dt = frappe.utils.get_datetime(value)
	return f"{dt.strftime('%A')}, {dt.day} {dt.strftime('%B %Y')} at {dt.strftime('%I:%M %p').lstrip('0')}"


def _interviewer_email_html(interviewer, candidate, role, round_name, when, feedback_url, agenda=None, candidate_email=None, candidate_phone=None):
	"""Interview assignment mail to an interviewer: short, plain, written the way a colleague would."""
	e = _plain_to_html
	first = (interviewer or "").strip().split(" ")[0] or "there"
	details = ", ".join(x for x in (candidate_email, candidate_phone) if x)
	agenda_html = ""
	if agenda and agenda.strip():
		agenda_html = f"<p>HR added a note for this interview:<br>{e(agenda.strip()).replace(chr(10), '<br>')}</p>"
	return (
		f'<div style="{_EMAIL_STYLE}">'
		f"<p>Hi {e(first)},</p>"
		f"<p>Could you take the {e(round_name)} interview with {e(candidate)} for the {e(role)} role? "
		f"It is on {e(_when_text(when))}.</p>"
		+ (f"<p>You can reach the candidate at {e(details)}.</p>" if details else "")
		+ agenda_html
		+ f'<p>Once you have spoken to them, please add your feedback in <a href="{e(feedback_url)}">this short form</a>.</p>'
		"<p>The link is yours alone, so please do not forward it.</p>"
		"<p>Thanks,<br>HR Team, Standard Touch</p>"
		"</div>"
	)


def _interview_confirmed_email_html(candidate, role, when):
	e = _plain_to_html
	return (
		f'<div style="{_EMAIL_STYLE}">'
		f"<p>Hi {e((candidate or '').strip().split(' ')[0] or 'there')},</p>"
		f"<p>Your interview for the {e(role)} role is booked for {e(_when_text(when))}.</p>"
		"<p>If that time no longer works, just reply to this email and we will find another.</p>"
		"<p>Thanks,<br>HR Team, Standard Touch</p>"
		"</div>"
	)


def _dedupe_emails(rows, window_seconds=10):
	"""One entry per email actually sent. The same send can be recorded as a Communication
	on the applicant, one on the Job Offer and an Email Queue row; keep the first of rows
	with the same subject created within `window_seconds` (callers pass preferred rows
	first). Different subjects (e.g. interview round 1 vs round 2) are always kept."""
	kept = []
	for r in rows:
		subj = (r.get("subject") or "").strip().lower()
		ts = r["creation"]
		dup = next((k for k in kept if (k.get("subject") or "").strip().lower() == subj and abs((k["creation"] - ts).total_seconds()) <= window_seconds), None)
		if dup is not None:
			# The Communication has no attachment list; keep the queue row's.
			if not dup.get("attachments") and r.get("attachments"):
				dup["attachments"] = r["attachments"]
			continue
		kept.append(r)
	return kept


def _recent_applicant_emails(applicant_id, within_seconds=None, limit=30):
	"""Emails (Communication records) linked to a Job Applicant, Job Offer, Interview, or recipient.

	Automated Messages are included: a Notification (for example "when status changes to
	Replied") records its mail as one, and the Email Queue row that also shows it is purged
	by Frappe after a while, which made shortlist mails disappear from the profile."""
	app_doc = frappe.get_doc("Job Applicant", applicant_id) if frappe.db.exists("Job Applicant", applicant_id) else None
	if not app_doc:
		return []

	offer_names = frappe.get_all("Job Offer", filters={"job_applicant": applicant_id}, pluck="name") or []
	interview_names = frappe.get_all("Interview", filters={"job_applicant": applicant_id}, pluck="name") or []

	conds = ["(reference_doctype = 'Job Applicant' AND reference_name = %(applicant_id)s)"]
	params = {"applicant_id": applicant_id, "limit": limit}

	if offer_names:
		conds.append("(reference_doctype = 'Job Offer' AND reference_name IN %(offer_names)s)")
		params["offer_names"] = tuple(offer_names)

	if interview_names:
		conds.append("(reference_doctype = 'Interview' AND reference_name IN %(interview_names)s)")
		params["interview_names"] = tuple(interview_names)

	if app_doc.email_id:
		conds.append("(recipients LIKE %(app_email)s)")
		params["app_email"] = f"%{app_doc.email_id}%"

	time_cond = ""
	if within_seconds:
		time_cond = "AND creation >= %(cutoff)s"
		params["cutoff"] = add_to_date(now_datetime(), seconds=-within_seconds)

	where_clause = " OR ".join(conds)
	rows = frappe.db.sql(
		f"""
		SELECT name, subject, recipients, content, creation, delivery_status, sent_or_received
		FROM `tabCommunication`
		WHERE communication_type IN ('Communication', 'Automated Message')
		  AND communication_medium = 'Email'
		  AND ({where_clause})
		  {time_cond}
		ORDER BY creation DESC
		LIMIT %(limit)s
		""",
		params,
		as_dict=True,
	)
	sent = [r for r in rows if r.get("sent_or_received") in (None, "Sent")]

	# Also include Frappe Notification / Email Queue entries (e.g. Shortlist
	# notifications) that do not create a Communication record.
	eq_conds = ["(eq.reference_doctype = 'Job Applicant' AND eq.reference_name = %(applicant_id)s)"]
	if app_doc.email_id:
		eq_conds.append("eqr.recipient = %(eq_email)s")
		params["eq_email"] = app_doc.email_id
	eq_where = " OR ".join(eq_conds)
	eq_rows = frappe.db.sql(
		f"""
		SELECT DISTINCT eq.name, eq.sender AS subject_fallback, eq.message AS content, eq.attachments AS queued_attachments,
		       eq.creation, eq.status AS delivery_status,
		       GROUP_CONCAT(DISTINCT eqr.recipient SEPARATOR ', ') AS recipients
		FROM `tabEmail Queue` eq
		LEFT JOIN `tabEmail Queue Recipient` eqr ON eqr.parent = eq.name
		WHERE ({eq_where})
		  {time_cond.replace('creation', 'eq.creation')}
		GROUP BY eq.name
		ORDER BY eq.creation DESC
		LIMIT %(limit)s
		""",
		params,
		as_dict=True,
	)
	for eq in eq_rows:
		try:
			# policy.default decodes folded / RFC 2047 "=?utf-8?b?...?=" subjects (BUG-21)
			subj, content, attachments = _mime_to_preview(eq.get("content"))
		except Exception:
			subj, content, attachments = "", "<p><em>Preview unavailable for this message.</em></p>", []
		# Frappe adds the attachments to the MIME only when it actually sends, so a
		# queued message lists them as file ids in `attachments`; show those names too.
		for name in _queued_attachment_names(eq.get("queued_attachments")):
			if name not in attachments:
				attachments.append(name)
		sent.append({
			"name": eq["name"],
			"subject": subj or "Notification Email",
			"recipients": eq.get("recipients") or app_doc.email_id or "",
			"content": content,
			"attachments": attachments,
			"creation": eq["creation"],
			"delivery_status": eq.get("delivery_status") or "Queued",
			"sent_or_received": "Sent",
		})

	# Communications first so a clean HTML record wins over the queue row of the same send.
	sent = _dedupe_emails([r for r in sent if "attachments" not in r] + [r for r in sent if "attachments" in r])
	sent.sort(key=lambda x: str(x.get("creation") or ""), reverse=True)
	return sent[:limit]


def _stage_dates(applicant_id, employee=None):
	"""When the candidate reached each pipeline step, from the records that already exist.
	{step_id: datetime}. A step with no reliable record is left out, never guessed."""
	from frappe.utils import get_datetime

	out = {}
	created = frappe.db.get_value("Job Applicant", applicant_id, "creation")
	if created:
		out["applied"] = created

	def first(doctype, filters, field="creation", order="asc"):
		rows = frappe.get_all(doctype, filters=filters, fields=[field], order_by=f"{field} {order}", limit=1)
		return rows[0][field] if rows else None

	def comment_date(prefix, order="asc"):
		for c in frappe.get_all("Comment", filters={"reference_doctype": "Job Applicant", "reference_name": applicant_id},
				fields=["content", "creation", "comment_type"], order_by=f"creation {order}"):
			if c.comment_type in ("Comment", "Info") and html.unescape(c.content or "").strip().startswith(prefix):
				return c.creation
		return None

	d = comment_date("Stage: Shortlisted") or comment_date("Shortlisted by HR.")
	if d:
		out["shortlisted"] = d
	ivs = frappe.get_all("Interview", filters={"job_applicant": applicant_id, "docstatus": ["!=", 2]}, fields=["name", "creation"], order_by="creation asc")
	if ivs:
		out["interview_scheduled"] = ivs[0].creation
		names = [i.name for i in ivs]
		fb = [first("Interview Feedback", {"interview": ["in", names], "docstatus": ["!=", 2]}, order="desc")]
		fb.append(first("Comment", {"reference_doctype": "Interview", "reference_name": ["in", names], "comment_type": "Comment", "content": ["like", "Feedback from %"]}, order="desc"))
		fb = [x for x in fb if x]
		if fb:
			out["interview_completed"] = max(fb, key=get_datetime)
	d = comment_date("Hiring Decision: SELECTED.", "desc")
	if d:
		out["selected"] = d
	offers = frappe.get_all("Job Offer", filters={"job_applicant": applicant_id, "docstatus": ["!=", 2]}, fields=["name", "status", "modified"], order_by="creation desc")
	if offers:
		# The offer email is filed on the Job Offer when sent from Offer Letters, and on the candidate when sent from the profile.
		sent = [first("Communication", {"reference_doctype": dt, "reference_name": ["in", names], "sent_or_received": "Sent", "subject": ["like", "Offer of Employment%"]})
			for dt, names in (("Job Offer", [o.name for o in offers]), ("Job Applicant", [applicant_id]))]
		sent = [x for x in sent if x]
		if sent:
			out["offer_sent"] = min(sent, key=get_datetime)
		accepted = next((o for o in offers if o.status == "Accepted"), None)
		if accepted:
			out["offer_accepted"] = accepted.modified  # no history table: the offer's last change is when it was accepted
	if employee:
		d = frappe.db.get_value("Employee", employee, "creation")
		if d:
			out["hired"] = d
	return out


def _offer_letter_on_file(applicant_id):
	"""Newest file attached to one of the candidate's Job Offers (the offer letter HR
	created or sent before), or None. The candidate's resume is never an offer letter."""
	offers = frappe.get_all("Job Offer", filters={"job_applicant": applicant_id}, pluck="name")
	if not offers:
		return None
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Job Offer", "attached_to_name": ["in", offers]},
		fields=["file_url", "file_name"], order_by="creation desc", limit=1,
	)
	return files[0] if files else None


@frappe.whitelist()
def get_applicant_emails(applicant_id):
	"""Emails sent to a candidate, for the 'Emails Sent' section of the profile."""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		return success_response(_recent_applicant_emails(applicant_id))
	except Exception as e:
		return error_response("Error loading candidate emails", e)


def _rejection_email_text(applicant_name, job_title):
	"""Default plain-text body of the rejection email (editable from the UI)."""
	role = job_title or "Position"
	return (
		f"Dear {applicant_name},\n\n"
		f"Thank you for taking the time to speak with us regarding the {role} role at Standard Touch.\n\n"
		"While we were impressed with your background, we have decided to move forward with another candidate who more closely matches our immediate technical needs for this role.\n\n"
		"We will keep your profile in our talent network for upcoming opportunities that align with your experience.\n\n"
		"We wish you all the best in your career search!"
	)


def _rejection_email_html(body_text):
	paragraphs = "".join(
		f"<p>{frappe.utils.escape_html(p.strip()).replace(chr(10), '<br>')}</p>"
		for p in (body_text or "").split("\n\n") if p.strip()
	)
	return (
		'<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">'
		f"{paragraphs}"
		'<hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" />'
		'<p style="font-size: 12px; color: #94a3b8;">Standard Touch Recruitment Team</p>'
		"</div>"
	)


@frappe.whitelist()
def get_rejection_email_preview(applicant_id):
	"""Default rejection email subject/body so HR can edit it before rejecting."""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		doc = frappe.get_doc("Job Applicant", applicant_id)
		job_label = (frappe.db.get_value("Job Opening", doc.job_title, "job_title") if doc.job_title else None) or doc.job_title
		return success_response({
			"to": doc.email_id,
			"subject": f"Update regarding your application for {job_label or 'Position'} — Standard Touch",
			"body": _rejection_email_text(doc.applicant_name, job_label),
		})
	except Exception as e:
		return error_response("Error building rejection email preview", e)


@frappe.whitelist()
def attach_resume(applicant_id, resume_attachment):
	"""Attach (or replace) the resume of an existing candidate."""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		if not set(frappe.get_roles()) & {"System Manager", "HR Manager", "HR User"}:
			return error_response("You do not have permission to attach resumes.")
		if not resume_attachment or not str(resume_attachment).startswith(("/files/", "/private/files/")):
			return error_response("Invalid resume file reference.")
		# RT3-08: must be a real uploaded file that is unattached or already belongs to this applicant.
		f = frappe.db.get_value("File", {"file_url": resume_attachment}, ["attached_to_doctype", "attached_to_name"], as_dict=True)
		if not f or (f.attached_to_name and (f.attached_to_doctype, f.attached_to_name) != ("Job Applicant", applicant_id)):
			return error_response("That file does not exist or belongs to another record.")
		frappe.db.set_value("Job Applicant", applicant_id, "resume_attachment", resume_attachment)
		frappe.db.commit()
		return success_response({"resume_attachment": resume_attachment}, message="Resume attached.")
	except Exception as e:
		return error_response("Error attaching resume", e)


@frappe.whitelist()
def remove_resume(applicant_id):
	"""Remove the resume attachment of an existing candidate."""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		if not set(frappe.get_roles()) & {"System Manager", "HR Manager", "HR User"}:
			return error_response("You do not have permission to remove resumes.")
		frappe.db.set_value("Job Applicant", applicant_id, "resume_attachment", None)
		frappe.db.commit()
		return success_response(message="Resume removed.")
	except Exception as e:
		return error_response("Error removing resume", e)


def _normalize_phone(phone):
	"""Return a 10-digit phone string (India), '+<digits>' for international, '' if empty, or None if invalid."""
	raw = (phone or "").strip()
	if not raw:
		return ""
	digits = "".join(ch for ch in raw if ch.isdigit())
	if len(digits) == 12 and digits.startswith("91") and raw.startswith("+"):
		digits = digits[2:]
	if raw.startswith("+") and not (len(digits) == 10):
		# International number: keep the country code (BUG-19). E.164 max is 15 digits.
		return "+" + digits if 8 <= len(digits) <= 15 else None
	return digits if len(digits) == 10 else None


@frappe.whitelist()
def shortlist_and_notify(applicant_id, notes=None):
	"""
	Shortlists candidate. (Candidate self-booking link has been removed as per requirements)
	"""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response(f"Applicant {applicant_id} does not exist.")

		doc = frappe.get_doc("Job Applicant", applicant_id)

		doc.status = "Replied"
		# Remove any existing booking tokens just in case
		doc.booking_token = None
		doc.booking_token_expiry = None
		if notes:
			doc.add_comment("Comment", f"Shortlisted by HR. Notes: {notes}")
		doc.add_comment("Info", "Stage: Shortlisted")  # dated record for the profile's progress bar, even when no note was typed
		doc.save(ignore_permissions=True)
		frappe.db.commit()

		# Shortlisting sends no email (self-booking link was removed), so do not
		# report unrelated queued mail such as "Application Received" (BUG-06).
		emails = []
		message = "Candidate shortlisted successfully."

		return success_response({
			"applicant_id": applicant_id,
			"status": "Replied",
			"email_sent": bool(emails),
			"emails": emails
		}, message=message)
	except Exception as e:
		return error_response(f"Error shortlisting candidate: {str(e)}", e)


@frappe.whitelist(allow_guest=True)
def get_available_slots(token):
	"""
	Public endpoint for candidate slot booking.
	Validates token and returns available time slots across the next 5 business days.
	"""
	try:
		if not token:
			return error_response("Booking token is required.")

		applicants = frappe.get_all(
			"Job Applicant",
			fields=["name", "applicant_name", "email_id", "job_title", "booking_token_expiry", "status", "booked_slot_time"],
			filters={"booking_token": token},
			limit=1
		)

		if not applicants:
			return error_response("Invalid or expired booking link. Please contact HR.")

		applicant = applicants[0]
		expiry = applicant.get("booking_token_expiry")
		if expiry and get_datetime(expiry) < now_datetime():
			return error_response("This interview booking link has expired. Please contact the HR team for a new link.")

		if applicant.get("status") == "Interview Scheduled" and applicant.get("booked_slot_time"):
			return success_response({
				"already_booked": True,
				"applicant_name": applicant.applicant_name,
				"job_title": applicant.job_title,
				"booked_slot_time": format_datetime(applicant.booked_slot_time),
			}, message="You have already scheduled your interview.")

		# Generate next 5 business days slots
		# Standard Touch slots: 10:00 AM, 11:30 AM, 02:00 PM, 03:30 PM, 05:00 PM
		daily_time_slots = ["10:00", "11:30", "14:00", "15:30", "17:00"]
		slots_by_date = []

		current_date = getdate()
		# Start from tomorrow or today afternoon
		day_offset = 1 if now_datetime().hour >= 15 else 0

		days_collected = 0
		while days_collected < 5:
			test_date = current_date + timedelta(days=day_offset)
			day_offset += 1
			# Skip Sunday (6) and Saturday (5) if standard weekend
			if test_date.weekday() in [5, 6]:
				continue

			date_str = test_date.strftime("%Y-%m-%d")
			formatted_header = test_date.strftime("%A, %b %d")

			slot_items = []
			for t in daily_time_slots:
				dt_str = f"{date_str} {t}:00"
				slot_dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")

				# Format friendly label
				label = slot_dt.strftime("%I:%M %p")
				slot_items.append({
					"datetime": dt_str,
					"time_label": label,
					"is_available": True
				})

			slots_by_date.append({
				"date": date_str,
				"date_formatted": formatted_header,
				"slots": slot_items
			})
			days_collected += 1

		return success_response({
			"applicant_name": applicant.applicant_name,
			"job_title": applicant.job_title or "Position",
			"already_booked": False,
			"days": slots_by_date
		})
	except Exception as e:
		return error_response("Error loading available interview slots", e)


@frappe.whitelist(allow_guest=True)
def book_slot(token, slot_datetime, interviewer=None):
	"""
	Public endpoint to confirm interview slot booking in 1 click.
	Creates Interview doc and updates applicant.
	"""
	try:
		if not token or not slot_datetime:
			return error_response("Missing token or slot datetime.")

		applicants = frappe.get_all(
			"Job Applicant",
			fields=["name", "applicant_name", "email_id", "job_title", "booking_token_expiry"],
			filters={"booking_token": token},
			limit=1
		)

		if not applicants:
			return error_response("Invalid or expired booking link.")

		app_info = applicants[0]
		if app_info.booking_token_expiry and get_datetime(app_info.booking_token_expiry) < now_datetime():
			return error_response("Invalid or expired booking link.")
		doc = frappe.get_doc("Job Applicant", app_info.name)

		# Check default interviewer from Job Opening if not passed
		if not interviewer and doc.job_title:
			interviewer = frappe.db.get_value("Job Opening", {"job_title": doc.job_title}, "default_interviewer")
		if not interviewer:
			# Fallback to current administrator or system user
			interviewer = "Administrator"

		# Create ERPNext Interview record
		interview_doc = frappe.new_doc("Interview")
		interview_doc.job_applicant = doc.name
		interview_doc.job_opening = doc.job_title
		# `scheduled_on` on the core Interview doctype is Date-only — assigning
		# the full datetime string here would silently drop the time, so split
		# it and store the time half in `from_time` as well.
		slot_date, slot_time = split_datetime(slot_datetime)
		interview_doc.scheduled_on = slot_date
		interview_doc.from_time = slot_time
		interview_doc.to_time = slot_time + timedelta(minutes=30)
		interview_doc.status = "Pending"
		interview_doc.flags.ignore_permissions = True
		interview_doc.flags.ignore_mandatory = True
		try:
			interview_doc.insert(ignore_permissions=True)
		except Exception as int_err:
			# Do not confirm a booking that has no Interview behind it.
			frappe.log_error(title="st_automation Interview", message=f"Interview creation failed: {int_err}")
			frappe.db.rollback()
			return error_response("We could not book this slot. Please pick another time or contact HR.")

		# Update applicant status
		doc.status = "Replied"
		doc.booked_slot_time = slot_datetime
		# Clear token to prevent replay
		doc.booking_token = None
		doc.save(ignore_permissions=True)
		frappe.db.commit()

		formatted_time = format_datetime(slot_datetime)

		# Send Confirmation Email
		if doc.email_id:
			try:
				role = frappe.db.get_value("Job Opening", doc.job_title, "job_title") or doc.job_title or "Position"
				subject = f"Confirmed: Interview for {role} — Standard Touch"
				message = _interview_confirmed_email_html(doc.applicant_name, role, slot_datetime)
				frappe.sendmail(
					recipients=[doc.email_id],
					cc=get_hr_manager_emails(),
					subject=subject,
					message=message,
					now=True
				)
			except Exception as e:
				frappe.log_error(title="st_automation Email", message=f"Failed to send confirmation email: {e}")

		return success_response({
			"applicant_name": doc.applicant_name,
			"job_title": doc.job_title,
			"slot_datetime": slot_datetime,
			"formatted_time": formatted_time
		}, message="Interview successfully scheduled!")
	except Exception as e:
		return error_response(f"Error booking slot: {str(e)}", e)


def generate_ics_content(subject, description, start_time, duration_hours=1):
	"""Generates an ICS file content for calendar invites."""
	from datetime import timedelta
	start_dt = get_datetime(start_time)
	end_dt = start_dt + timedelta(hours=duration_hours)
	
	dtstamp = now_datetime().strftime('%Y%m%dT%H%M%SZ')
	dtstart = start_dt.strftime('%Y%m%dT%H%M%S')
	dtend = end_dt.strftime('%Y%m%dT%H%M%S')
	
	ics = [
		"BEGIN:VCALENDAR",
		"VERSION:2.0",
		"PRODID:-//Standard Touch//HR Ops//EN",
		"CALSCALE:GREGORIAN",
		"METHOD:REQUEST",
		"BEGIN:VEVENT",
		f"DTSTAMP:{dtstamp}",
		f"DTSTART:{dtstart}",
		f"DTEND:{dtend}",
		f"SUMMARY:{subject}",
		f"DESCRIPTION:{description}",
		"STATUS:CONFIRMED",
		"SEQUENCE:0",
		"BEGIN:VALARM",
		"TRIGGER:-PT15M",
		"ACTION:DISPLAY",
		"DESCRIPTION:Reminder",
		"END:VALARM",
		"END:VEVENT",
		"END:VCALENDAR"
	]
	return "\r\n".join(ics)

@frappe.whitelist(allow_guest=True)
def submit_guest_feedback():
    """Endpoint for interviewers to submit feedback via a secure token.
    Expected GET/POST params:
        token: secure token generated per interviewer
        interview: Interview document name
        feedback: textual feedback (POST)
        rating: optional numeric rating (POST)
    """
    token = frappe.form_dict.get('token')
    interview_name = frappe.form_dict.get('interview')
    feedback = frappe.form_dict.get('feedback')
    rating = frappe.form_dict.get('rating')

    if not token or not interview_name:
        return error_response('Missing token or interview identifier')

    interview = frappe.get_doc('Interview', interview_name)
    # feedback_token stored as JSON mapping interviewer -> token
    token_map = {}
    try:
        token_map = json.loads(interview.feedback_token or '{}')
    except Exception:
        pass
    # Find interviewer associated with token
    interviewer = None
    for emp, tkn in token_map.items():
        if tkn == token:
            interviewer = emp
            break
    if not interviewer:
        return error_response('Invalid or expired feedback token')

    # Record feedback as a comment on the Interview
    # Map Employee ID → User ID (email) since Frappe Comment.comment_by
    # expects a User, not an Employee record name.
    user_id = frappe.db.get_value("Employee", interviewer, "user_id") or frappe.session.user
    comment_text = f"Feedback from {interviewer}: {feedback}"
    if rating:
        comment_text += f" (Rating: {rating})"
    interview.add_comment('Feedback', comment_text, comment_by=user_id)
    interview.flags.ignore_mandatory = True
    interview.save(ignore_permissions=True)
    frappe.db.commit()
    return success_response(message='Feedback submitted successfully')


@frappe.whitelist()
def schedule_interview_round(applicant_id, round_number, interviewers, scheduled_time, custom_subject=None, custom_notes=None):
	"""
	Schedules a specific interview round (1, 2, or 3) for a candidate.
	Sends calendar invites (.ics) to all selected interviewers.
	"""
	try:
		if not applicant_id or not round_number or not scheduled_time:
			return error_response("Applicant ID, round number, and scheduled time are required.")

		if isinstance(interviewers, str):
			interviewers = json.loads(interviewers)

		if not interviewers:
			return error_response("At least one interviewer must be selected.")

		if get_datetime(scheduled_time) < add_to_date(now_datetime(), minutes=-5):
			return error_response("Interview time cannot be in the past.")

		agenda = frappe.utils.strip_html(custom_notes or "").strip()
		if len(agenda) > _MAX_AGENDA:
			return error_response(f"The agenda is too long (maximum {_MAX_AGENDA} characters).")

		doc = frappe.get_doc("Job Applicant", applicant_id)

		# Determine Round Label
		round_labels = {1: "Round 1 (Initial)", 2: "Round 2 (Technical)", 3: "Round 3 (Final/Managerial)"}
		round_name = round_labels.get(int(round_number), f"Round {round_number}")

		# Create Interview Record
		interview_doc = frappe.new_doc("Interview")
		interview_doc.job_applicant = doc.name
		
		# Resolve job_opening safely to avoid LinkValidationError from core ERPNext
		job_opening_id = doc.job_title
		if job_opening_id and not frappe.db.exists("Job Opening", job_opening_id):
			# Resolve by title; never auto-create (and publish) a new Job
			# Opening just because an applicant carried free text.
			job_opening_id = frappe.db.get_value("Job Opening", {"job_title": job_opening_id}) or None
			if job_opening_id:
				doc.db_set("job_title", job_opening_id)

		if job_opening_id:
			interview_doc.job_opening = job_opening_id
			
		# `scheduled_on` is Date-only on the core Interview doctype — split
		# out the time half into `from_time`/`to_time` too, or the time the
		# HR user actually picked is silently discarded.
		sched_date, sched_time = split_datetime(scheduled_time)
		interview_doc.scheduled_on = sched_date
		interview_doc.from_time = sched_time
		interview_doc.to_time = sched_time + timedelta(minutes=30)
		interview_doc.status = "Pending"
		
		# Add Interviewers to child table (deduplicated)
		seen_users = set()
		for emp in dict.fromkeys(interviewers):
			user_id = frappe.db.get_value("Employee", emp, "user_id")
			if not user_id:
				email = frappe.db.get_value("Employee", emp, "company_email") or frappe.db.get_value("Employee", emp, "personal_email")
				if email and frappe.db.exists("User", email):
					user_id = email
			if user_id and user_id not in seen_users:
				seen_users.add(user_id)
				interview_doc.append("interview_details", {
					"interviewer": user_id
				})
			
		# Optional: add a custom field or append to remarks to denote the round
		interview_doc.flags.ignore_permissions = True
		interview_doc.flags.ignore_mandatory = True
		interview_doc.insert(ignore_permissions=True)
		
		if agenda:
			# The invite email carries the agenda, but the interviewer also needs it in the
			# app (My Interviews, candidate profile, scorecard), so keep it on the Interview.
			interview_doc.add_comment("Comment", _AGENDA_PREFIX + agenda)

		# Log the round action
		doc.add_comment("Comment", f"Scheduled {round_name} for {format_datetime(scheduled_time)} with {', '.join(interviewers)}")
		doc.save(ignore_permissions=True)

		# Fetch emails for all selected interviewers (who are Employees)
		interviewer_emails = {}  # emp -> email
		for emp in interviewers:
			email = frappe.db.get_value("Employee", emp, "company_email") or frappe.db.get_value("Employee", emp, "personal_email")
			if email:
				interviewer_emails[emp] = email

		# Generate a unique feedback token per interviewer and store on the interview doc
		feedback_token_map = {}
		for emp in interviewers:
			feedback_token_map[emp] = generate_secure_token(prefix="fb_")

		# Store the feedback token map as JSON on the interview doc (custom field)
		try:
			frappe.db.set_value("Interview", interview_doc.name, "feedback_token", json.dumps(feedback_token_map), update_modified=False)
		except Exception:
			# If field doesn't exist yet, just log and continue
			frappe.log_error(title="st_automation", message="feedback_token field not yet on Interview doctype. Please add it as a custom field.")

		# Generate ICS and send emails
		site_url = frappe.utils.get_url()
		emails_sent = 0
		if interviewer_emails:
			subject = custom_subject.strip() if custom_subject and custom_subject.strip() else f"Interview Scheduled: {round_name} with {doc.applicant_name}"
			description = f"Please conduct {round_name} for {doc.applicant_name} ({doc.job_title}).\nCandidate Email: {doc.email_id}\nCandidate Phone: {doc.phone_number}"
			if custom_notes and custom_notes.strip():
				description += f"\n\nNotes/Agenda:\n{custom_notes.strip()}"
			ics_content = generate_ics_content(subject, description, scheduled_time)

			role_title = (frappe.db.get_value("Job Opening", doc.job_title, "job_title") if doc.job_title else None) or doc.job_title or "open"

			for emp, email in interviewer_emails.items():
				token = feedback_token_map.get(emp, "")
				# `/interview-feedback` is not a registered Frappe route and 404s —
				# `/hr-ops` is the actual SPA shell, and it already detects this
				# same public-feedback mode via the `token` query param (see
				# App.jsx's `searchParams.has('token')` check), same pattern as
				# the working onboarding/exit `?onboarding_token=`/`?exit_token=` links.
				feedback_url = f"{site_url}/hr-ops?token={token}&interview={interview_doc.name}"
				emp_name = frappe.db.get_value("Employee", emp, "employee_name") or emp

				message = _interviewer_email_html(
					emp_name, doc.applicant_name, role_title, round_name, scheduled_time, feedback_url,
					agenda=frappe.utils.strip_html(custom_notes) if custom_notes else None,
					candidate_email=doc.email_id, candidate_phone=doc.phone_number,
				)

				try:
					frappe.sendmail(
						recipients=[email],
						cc=get_hr_manager_emails(),
						subject=subject,
						message=message,
						attachments=[{
							"fname": "invite.ics",
							"fcontent": ics_content.encode("utf-8")
						}],
						now=True
					)
					emails_sent += 1
				except Exception as mail_err:
					frappe.log_error(title="st_automation Email", message=f"Failed to send interview email to {email}: {mail_err}")

		if emails_sent:
			try:
				frappe.get_doc({
					"doctype": "Communication",
					"communication_type": "Communication",
					"communication_medium": "Email",
					"sent_or_received": "Sent",
					"subject": subject,
					"content": message,
					"sender": frappe.session.user,
					"recipients": ", ".join(interviewer_emails.values()),
					"reference_doctype": "Job Applicant",
					"reference_name": doc.name,
				}).insert(ignore_permissions=True)
			except Exception as comm_err:
				frappe.log_error(title="st_automation Communication", message=f"Failed to log interview email: {comm_err}")

		frappe.db.commit()
		if emails_sent:
			plural = "interviewer" if emails_sent == 1 else "interviewers"
			return success_response(message=f"{round_name} scheduled. Calendar invite sent to {emails_sent} {plural}.")
		if interviewer_emails:
			return success_response(
				message=f"{round_name} scheduled, but the invite email could not be sent. Check the outgoing email settings and tell the interviewers yourself."
			)
		return success_response(
			message=f"{round_name} scheduled. No calendar invite was sent: the selected interviewers have no email address on file."
		)

	except Exception as e:
		return error_response(f"Error scheduling round {round_number}: {str(e)}", e)


def _derived_stage(applicant_id):
	"""Kanban stage id for one applicant (raw Job Applicant.status is not the pipeline stage)."""
	try:
		board = (get_pipeline().get("data") or {}).get("board") or {}
		for stage, items in board.items():
			if any(i.get("name") == applicant_id for i in items):
				return stage
	except Exception:
		pass
	return None


@frappe.whitelist()
def get_applicant_details(applicant_id):
	"""Returns the full applicant profile, used when opening the candidate modal directly."""
	try:
		# Staff see everything. Anyone else must be an assigned interviewer of this
		# applicant and gets a trimmed, read-only profile (the guard lets them in).
		from st_automation.api.guard import MODULE_ROLES
		is_staff = bool(set(frappe.get_roles()) & MODULE_ROLES["recruitment"])
		if is_staff and not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		if not is_staff:
			assigned = frappe.db.sql(
				"""select 1 from `tabInterview Detail` d join `tabInterview` i on i.name = d.parent
				where i.job_applicant = %s and d.interviewer = %s limit 1""",
				(applicant_id, frappe.session.user),
			)
			if not assigned:
				return error_response("You are not assigned to an interview for this candidate.")

		# Fetch with ignore_permissions so interviewers can load candidate profiles.
		# Access is gated above (staff role or assigned interviewer).
		frappe.flags.ignore_permissions = True
		try:
			doc = frappe.get_doc("Job Applicant", applicant_id)
		finally:
			frappe.flags.ignore_permissions = False

		# Map basic fields
		applicant = {
			"name": doc.name,
			"applicant_name": doc.applicant_name,
			"email_id": doc.email_id,
			"phone_number": doc.phone_number,
			"job_title": doc.job_title,
			"job_opening_title": (frappe.db.get_value("Job Opening", doc.job_title, "job_title") if doc.job_title else None) or doc.job_title,
			"status": doc.status,
			"stage": doc.status,
			"pipeline_stage": _derived_stage(doc.name),
			"creation": doc.creation,
			"resume_attachment": doc.resume_attachment,
			"booking_token": doc.booking_token,
			"booking_token_expiry": doc.booking_token_expiry,
			"talent_pool_tag": doc.talent_pool_tag,
			"interview_rating_summary": doc.interview_rating_summary,
			"booked_slot_time": doc.booked_slot_time,
			"benched_from_stage": doc.get("benched_from_stage"),
			"reconsidered_from": doc.get("reconsidered_from"),
			"signed_contract": doc.get("signed_contract"),
		}
		if is_staff:
			applicant["offer_letter_file"] = _offer_letter_on_file(doc.name)
			latest_offer = frappe.db.get_value(
				"Job Offer", {"job_applicant": doc.name, "docstatus": ["!=", 2]}, ["name", "status"], as_dict=True, order_by="creation desc"
			)
			applicant["offer"] = {"name": latest_offer.name, "status": latest_offer.status} if latest_offer else None
		if doc.status == "Rejected":
			for c in frappe.get_all(
				"Comment",
				filters={"reference_doctype": "Job Applicant", "reference_name": doc.name, "comment_type": "Comment",
					"content": ["like", "%Hiring Decision: REJECTED%"]},
				fields=["content"], order_by="creation desc", limit=1,
			):
				text = frappe.utils.strip_html(c.content or "")
				applicant["rejection_reason"] = text.split("Reason:", 1)[1].strip() if "Reason:" in text else ""

		is_benched = doc.status in ("Hold", "On Bench", "Talent Pool") or getattr(doc, "talent_pool_tag", None) == "On Bench"
		if doc.email_id and not is_benched:
			emp_name = frappe.db.get_value("Employee", {"personal_email": doc.email_id}, "name") or frappe.db.get_value("Employee", {"company_email": doc.email_id}, "name")
			if emp_name:
				applicant["employee"] = emp_name
		if is_staff:
			applicant["stage_dates"] = {k: str(v) for k, v in _stage_dates(doc.name, applicant.get("employee")).items()}

		if not is_staff:
			# Interviewers get the profile and CV only: no booking token, decisions,
			# other interviewers' feedback or linked employee.
			for k in ("booking_token", "booking_token_expiry", "talent_pool_tag", "interview_rating_summary",
				"booked_slot_time", "rejection_reason", "employee", "pipeline_stage", "status", "stage",
				"benched_from_stage", "reconsidered_from", "signed_contract"):
				applicant.pop(k, None)
			applicant["read_only"] = True

		return success_response(applicant)
	except Exception as e:
		return error_response("Error loading candidate profile", e)


@frappe.whitelist()
def get_active_candidates(company=None):
	"""Returns candidates in the active 'Replied' stage for ad-hoc scheduling."""
	try:
		filters = {"status": "Replied"}
		if company:
			# Get jobs for this company
			jobs = frappe.get_all("Job Opening", filters={"company": company}, pluck="name")
			if jobs:
				filters["job_title"] = ["in", jobs]
			else:
				# If company has no jobs, it has no candidates
				return success_response({"candidates": []})
				
		candidates = frappe.get_all(
			"Job Applicant",
			filters=filters,
			fields=["name", "applicant_name", "job_title", "email_id"],
			order_by="creation desc"
		)
		return success_response({"candidates": candidates})
	except Exception as e:
		return error_response("Error loading active candidates", e)


_AGENDA_PREFIX = "Agenda: "
_MAX_AGENDA = 2000


def _interview_agendas(interview_names):
	"""{interview name: agenda text} for the optional agenda/instructions HR entered when
	scheduling. Stored as a Comment on the Interview (the Interview doctype has no field
	for it); the newest one wins."""
	if not interview_names:
		return {}
	rows = frappe.get_all(
		"Comment",
		filters={"reference_doctype": "Interview", "reference_name": ["in", list(interview_names)],
			"comment_type": "Comment", "content": ["like", _AGENDA_PREFIX + "%"]},
		fields=["reference_name", "content"], order_by="creation asc",
	)
	# Frappe stores comment text HTML-escaped ("&" -> "&amp;"); the UI renders plain text.
	return {r.reference_name: html.unescape(r.content[len(_AGENDA_PREFIX):]).strip() for r in rows}


def _fit_data_field(text, limit=140):
	"""Shorten text for a 140-character Data field. Frappe measures the HTML-escaped value
	("&" becomes "&amp;"), so shorten until the escaped text fits, not the raw text."""
	if len(html.escape(text)) <= limit:
		return text
	cut = text
	while cut and len(html.escape(cut)) > limit - 3:
		cut = cut[:-1]
	return cut.rstrip() + "..."


def _clean_scorecard(scorecard):
	"""Validate the optional technical / communication ratings. Returns {"tech_rating": n, ...}."""
	if isinstance(scorecard, str):
		try:
			scorecard = json.loads(scorecard) if scorecard.strip() else {}
		except ValueError:
			raise ValueError("The scorecard could not be read.")
	if not isinstance(scorecard, dict):
		return {}
	out = {}
	for key in ("tech_rating", "comm_rating"):
		raw = scorecard.get(key)
		if raw in (None, "", 0, "0"):
			continue
		try:
			if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
				raise ValueError
			val = int(raw)
		except (TypeError, ValueError):
			raise ValueError("Technical and communication ratings must be whole numbers from 1 to 5.")
		if not 1 <= val <= 5:
			raise ValueError("Technical and communication ratings must be whole numbers from 1 to 5.")
		out[key] = val
	return out


def _parse_feedback_comment(content, creation=None):
	"""Parse a feedback Comment into fields, or None if it is not one.

	"Feedback from X: Rating 4/5 | Pass | [Tech 4/5 | Comm 3/5 |] notes [| Conflict explained: ...]"
	Older comments have no Tech/Comm segments. Free-text notes come last, so a "|" inside
	them is kept."""
	import re
	if not (content or "").startswith("Feedback from "):
		return None
	content = html.unescape(content)  # comments are stored HTML-escaped
	head, sep, rest = content.partition(":")
	if not sep:
		return None
	parts = [p.strip() for p in rest.split("|")]
	if len(parts) < 3:
		return None
	m = re.search(r"([1-5])/5", parts[0])
	scores, i = {}, 2
	while i < len(parts):
		sm = re.fullmatch(r"(Tech|Comm)\s+([1-5])/5", parts[i])
		if not sm:
			break
		scores["tech_rating" if sm.group(1) == "Tech" else "comm_rating"] = int(sm.group(2))
		i += 1
	notes = " | ".join(parts[i:]).strip()
	conflict = ""
	if " | Conflict explained: " in notes:
		notes, conflict = notes.split(" | Conflict explained: ", 1)
	rating = f"{m.group(1)}/5" if m else parts[0]
	return {
		"interviewer": head.replace("Feedback from ", "").strip(),
		"rating": rating,
		"result": parts[1],
		"tech_rating": scores.get("tech_rating"),
		"comm_rating": scores.get("comm_rating"),
		"notes": notes.strip(),
		"conflict_explanation": conflict.strip(),
		"feedback": f"{parts[0]} - {notes.strip()}",
		"creation": creation,
	}


@frappe.whitelist()
def get_applicant_interviews(applicant_id):
	"""Fetches all scheduled interviews for a specific applicant."""
	try:
		interviews = frappe.get_all(
			"Interview",
			filters={"job_applicant": applicant_id},
			fields=["name", "job_opening", "scheduled_on", "from_time", "status", "creation"]
		)

		# RT3-06: feedback is staff-only; an assigned interviewer sees just their own interviews.
		from st_automation.api.guard import MODULE_ROLES
		is_staff = bool(set(frappe.get_roles()) & MODULE_ROLES["recruitment"])
		if not is_staff:
			mine = set(frappe.get_all("Interview Detail", filters={"interviewer": frappe.session.user}, pluck="parent"))
			interviews = [i for i in interviews if i.name in mine]
		agendas = _interview_agendas([i.name for i in interviews])
		my_employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")

		# For each interview, we can find the assigned interviewers from Interview Detail
		for iv in interviews:
			details = frappe.get_all("Interview Detail", filters={"parent": iv.name}, fields=["interviewer"])
			iv["interviewers"] = [d.interviewer for d in details]
			# Human-readable names so the UI can show who the interview is
			# assigned to, not just two-letter initials of an email address.
			iv["interviewer_employees"] = [
				frappe.db.get_value("Employee", {"user_id": u}, "name") for u in iv["interviewers"]
			]
			iv["interviewer_names"] = [
				frappe.db.get_value("User", u, "full_name") or u for u in iv["interviewers"]
			]

			# Fetch feedbacks from Comments on the Interview
			iv["feedbacks"] = []
			comments = frappe.get_all(
				"Comment",
				filters={"reference_doctype": "Interview", "reference_name": iv.name, "comment_type": "Comment"},
				fields=["content", "creation"]
			)
			for c in comments:
				fb = _parse_feedback_comment(c.content, c.creation)
				if fb:
					iv["feedbacks"].append(fb)
			if not is_staff:
				# An interviewer sees only their own feedback, not other interviewers'. Feedback
				# from the emailed link is stored under the Employee id, not the user id.
				me = {frappe.session.user, my_employee}
				iv["feedbacks"] = [f for f in iv["feedbacks"] if f["interviewer"] in me]
			for fb in iv["feedbacks"]:
				fb["interviewer_name"] = frappe.db.get_value("User", fb["interviewer"], "full_name") or frappe.db.get_value("Employee", fb["interviewer"], "employee_name") or fb["interviewer"]
			iv["agenda"] = agendas.get(iv.name, "")


		# Sort by scheduled_on descending (before combining it with from_time below)
		interviews.sort(key=lambda x: x.scheduled_on or x.creation, reverse=True)

		# `scheduled_on` is Date-only on the core Interview doctype — combine
		# it with `from_time` into one datetime string for the frontend, or
		# the time the interview was actually scheduled for gets lost.
		for iv in interviews:
			iv["scheduled_on"] = combine_date_time(iv["scheduled_on"], iv.pop("from_time", None))

		return success_response(interviews)
	except Exception as e:
		return error_response(f"Failed to fetch interviews: {str(e)}", e)


def _interview_has_feedback(interview_name):
	return bool(frappe.db.exists("Interview Feedback", {"interview": interview_name})) or bool(
		frappe.db.exists("Comment", {"reference_doctype": "Interview", "reference_name": interview_name, "content": ["like", "Feedback from %"]})
	)


@frappe.whitelist()
def update_interview(interview_id, scheduled_time=None, interviewers=None):
	"""Reschedules an interview and/or changes its interviewers (before feedback exists)."""
	try:
		if not interview_id or not frappe.db.exists("Interview", interview_id):
			return error_response("Interview not found.")
		doc = frappe.get_doc("Interview", interview_id)
		if doc.status != "Pending":
			return error_response(f"This interview is already {doc.status} and can no longer be changed.")
		if _interview_has_feedback(interview_id):
			return error_response("Feedback has already been submitted for this interview, so it can no longer be changed.")

		changes = []
		new_schedule = None
		if scheduled_time:
			if get_datetime(scheduled_time) < add_to_date(now_datetime(), minutes=-5):
				return error_response("Interview time cannot be in the past.")
			sched_date, sched_time = split_datetime(scheduled_time)
			new_schedule = {
				"scheduled_on": sched_date,
				"from_time": sched_time,
				"to_time": sched_time + timedelta(minutes=30),
			}
			changes.append(f"time to {format_datetime(scheduled_time)}")

		if interviewers is not None:
			if isinstance(interviewers, str):
				interviewers = json.loads(interviewers)
			if not interviewers:
				return error_response("At least one interviewer must be selected.")
			users = []
			for emp in interviewers:
				user_id = frappe.db.get_value("Employee", emp, "user_id")
				if not user_id:
					email = frappe.db.get_value("Employee", emp, "company_email") or frappe.db.get_value("Employee", emp, "personal_email")
					if email and frappe.db.exists("User", email):
						user_id = email
				if user_id:
					users.append(user_id)
			if not users:
				return error_response("None of the selected interviewers has a user account.")
			doc.set("interview_details", [])
			for u in users:
				doc.append("interview_details", {"interviewer": u})
			changes.append("interviewers to " + ", ".join(users))

		if not changes:
			return error_response("Nothing to update.")

		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		# HRMS marks `scheduled_on` as set-only-once, so a normal save rejects a
		# reschedule. Write the schedule fields directly, after the save.
		if new_schedule:
			frappe.db.set_value("Interview", doc.name, new_schedule, update_modified=True)
		if doc.job_applicant and frappe.db.exists("Job Applicant", doc.job_applicant):
			frappe.get_doc("Job Applicant", doc.job_applicant).add_comment("Comment", f"Interview {doc.name} updated: " + "; ".join(changes))
		frappe.db.commit()
		return success_response({"name": doc.name}, message=f"Interview {doc.name} updated.")
	except Exception as e:
		return error_response(f"Error updating interview: {str(e)}", e)


@frappe.whitelist()
def cancel_interview(interview_id):
	"""Cancels (deletes) a pending interview that has no feedback yet."""
	try:
		if not interview_id or not frappe.db.exists("Interview", interview_id):
			return error_response("Interview not found.")
		doc = frappe.get_doc("Interview", interview_id)
		if doc.status != "Pending":
			return error_response(f"This interview is already {doc.status} and cannot be cancelled.")
		if _interview_has_feedback(interview_id):
			return error_response("Feedback has already been submitted for this interview, so it cannot be cancelled.")
		applicant = doc.job_applicant
		frappe.delete_doc("Interview", interview_id, ignore_permissions=True, force=True)
		if applicant and frappe.db.exists("Job Applicant", applicant):
			frappe.get_doc("Job Applicant", applicant).add_comment("Comment", f"Interview {interview_id} was cancelled.")
		frappe.db.commit()
		return success_response({"name": interview_id}, message=f"Interview {interview_id} cancelled.")
	except Exception as e:
		return error_response(f"Error cancelling interview: {str(e)}", e)


@frappe.whitelist()
def get_my_interviews():
	"""Returns list of upcoming and past interviews for the interviewer."""
	try:
		user = frappe.session.user
		roles = frappe.get_roles(user)
		is_hr_admin = (
			user == "Administrator"
			or "System Manager" in roles
			or "HR Manager" in roles
			or "HR User" in roles
		)

		if is_hr_admin:
			# HR staff see all interviews
			interviews = frappe.get_all(
				"Interview",
				fields=["name", "job_applicant", "job_opening", "scheduled_on", "from_time", "status"],
				order_by="scheduled_on desc",
				limit=50
			)
		else:
			# Regular users only see interviews they're assigned to
			my_interview_names = frappe.get_all(
				"Interview Detail",
				filters={"interviewer": user},
				pluck="parent"
			)
			if not my_interview_names:
				return success_response({"interviews": []})
			interviews = frappe.get_all(
				"Interview",
				filters={"name": ["in", my_interview_names]},
				fields=["name", "job_applicant", "job_opening", "scheduled_on", "from_time", "status"],
				order_by="scheduled_on desc",
				limit=50
			)

		agendas = _interview_agendas([i.name for i in interviews])
		results = []
		for item in interviews:
			app_name = ""
			resume_url = ""
			phone = ""
			email = ""
			if item.get("job_applicant"):
				app_data = frappe.db.get_value(
					"Job Applicant",
					item["job_applicant"],
					["applicant_name", "resume_attachment", "email_id", "phone_number"],
					as_dict=True
				)
				if app_data:
					app_name = app_data.get("applicant_name")
					resume_url = app_data.get("resume_attachment")
					phone = app_data.get("phone_number")
					email = app_data.get("email_id")

			results.append({
				"interview_id": item.name,
				"applicant_id": item.job_applicant,
				"applicant_name": app_name or item.job_applicant,
				"job_title": item.job_opening or "Position",
				"scheduled_on": combine_date_time(item.scheduled_on, item.from_time),
				"status": item.status,
				"resume_attachment": resume_url,
				"email": email,
				"phone": phone,
				"agenda": agendas.get(item.name, ""),
			})

		return success_response({"interviews": results})
	except Exception as e:
		return error_response("Error loading interviews", e)


_POSITIVE_RECOMMENDATIONS = ("Strong Hire", "Strongly Recommend")
_NEGATIVE_RECOMMENDATIONS = ("Fail", "Do Not Recommend")
_MIN_CONFLICT_EXPLANATION = 15


def _rating_recommendation_conflict(rating, recommendation):
	"""True when a score and the hiring recommendation point in opposite directions.

	Conflicting feedback is still accepted (the reviewer may have a real reason),
	but a written explanation is then required. Historical records are never
	re-evaluated or modified by this rule.
	"""
	return (recommendation in _POSITIVE_RECOMMENDATIONS and rating <= 2) or (
		recommendation in _NEGATIVE_RECOMMENDATIONS and rating >= 4
	)


@frappe.whitelist(allow_guest=True)
def submit_interview_feedback(interview_id, rating, recommendation, comments, scorecard=None, token=None, conflict_explanation=None):
	"""
	Submits structured interview feedback and moves candidate to 'Interview Completed'.

	Called two ways:
	  - By a logged-in HR/interviewer user from the in-app Feedback Scorecard
	    modal (no `token` — the session itself is the authorization).
	  - By an unauthenticated interviewer from the public emailed feedback
	    link (`token` required — this is `allow_guest=True`, so the token is
	    the *only* thing standing between this endpoint and anyone who can
	    guess an `interview_id`, and must be validated against the specific
	    per-interviewer token map stored on the Interview doc).
	"""
	try:
		if not interview_id:
			return error_response("Interview ID is required.")

		interview = frappe.get_doc("Interview", interview_id)

		# --- input validation (applies to both the in-app and public paths) ---
		try:
			rating_val = int(rating)
		except (ValueError, TypeError):
			return error_response("Rating must be a whole number from 1 to 5.")
		if rating_val < 1 or rating_val > 5:
			return error_response("Rating must be a whole number from 1 to 5.")
		rating = rating_val
		if recommendation not in FEEDBACK_RECOMMENDATIONS:
			return error_response("Please choose a valid hiring recommendation.")
		try:
			scores = _clean_scorecard(scorecard)
		except ValueError as ve:
			return error_response(str(ve))
		comments = (comments or "").strip()
		if not comments:
			return error_response("Please add a short comment explaining your rating.")
		if len(comments) > 2000:
			return error_response("Comments are too long (maximum 2000 characters).")
		conflict_explanation = (conflict_explanation or "").strip()
		has_conflict = _rating_recommendation_conflict(rating, recommendation)
		if has_conflict and len(conflict_explanation) < _MIN_CONFLICT_EXPLANATION:
			return error_response(
				f"Your rating ({rating}/5) and recommendation ({recommendation}) disagree. "
				f"Please explain why (at least {_MIN_CONFLICT_EXPLANATION} characters)."
			)
		if len(conflict_explanation) > 1000:
			return error_response("The explanation is too long (maximum 1000 characters).")

		if token:
			# Guest path: the token must match one of the per-interviewer
			# tokens generated when this round was scheduled, and is
			# consumed on successful use (the emailed link is one-time-use,
			# as the public page itself tells the interviewer).
			raw_map = interview.get("feedback_token")
			token_map = frappe.parse_json(raw_map) if raw_map else {}
			matched_employee = next((emp for emp, t in token_map.items() if t == token), None)
			if not matched_employee:
				return error_response("This feedback link is invalid or has already been used.")
			del token_map[matched_employee]
			# Set on the in-memory doc (not a direct db.set_value) — this
			# object still gets a full `.save()` a few lines down for the
			# status change, which would otherwise overwrite a direct DB
			# update with this doc's own stale, pre-consumption token map.
			interview.feedback_token = json.dumps(token_map)
		elif not frappe.session.user or frappe.session.user == "Guest":
			# No token and no logged-in session — neither authorization path applies.
			return error_response("Not permitted. This feedback link may be invalid.")
		else:
			# Logged-in path: only an assigned interviewer may score.
			assigned = [d.interviewer for d in frappe.get_all("Interview Detail", filters={"parent": interview.name}, fields=["interviewer"])]
			if frappe.session.user not in assigned:
				return error_response("You are not assigned to this interview, so you cannot submit feedback for it.")
			if frappe.db.exists("Comment", {"reference_doctype": "Interview", "reference_name": interview.name, "content": ["like", f"Feedback from {frappe.session.user}:%"]}):
				return error_response("You have already submitted feedback for this interview.")

		assigned_interviewers = [
			d.interviewer for d in frappe.get_all("Interview Detail", filters={"parent": interview.name}, fields=["interviewer"])
		]
		existing_feedbacks = frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Interview", "reference_name": interview.name, "content": ["like", "Feedback from %"]},
			fields=["content"],
		)
		# Only mark Cleared once all assigned interviewers have submitted (including this one).
		if not assigned_interviewers or (len(existing_feedbacks) + 1) >= len(assigned_interviewers):
			interview.status = "Cleared"
		interview.flags.ignore_mandatory = True
		interview.save(ignore_permissions=True)

		applicant_id = interview.job_applicant
		if applicant_id and frappe.db.exists("Job Applicant", applicant_id):
			app_doc = frappe.get_doc("Job Applicant", applicant_id)
			# Never pull a decided candidate (Rejected/Accepted/Hold...) back to Replied.
			if app_doc.status in ("Open", "Replied"):
				app_doc.status = "Replied"
			submitter = matched_employee if token else frappe.session.user
			score_text = "".join(
				f" | {label}: {scores[k]}/5" for k, label in (("tech_rating", "Tech"), ("comm_rating", "Comm")) if k in scores
			)
			summary = f"[{submitter}] Rating: {rating}/5 | Rec: {recommendation}{score_text} | Notes: {comments}"
			if has_conflict:
				summary += f" | Conflict explained: {conflict_explanation}"
			# `interview_rating_summary` is a Data field capped at 140 chars —
			# any candidate feedback with a moderately detailed comment blew
			# past that and threw a validation error on save (surfaced to the
			# submitter, confusingly, as "Invalid Link" by the public feedback
			# page's generic error handler). The full, untruncated text still
			# goes into the comment below, which has no such length limit.
			app_doc.interview_rating_summary = _fit_data_field(summary)
			app_doc.add_comment("Comment", f"Interview Feedback: {summary}")
			app_doc.save(ignore_permissions=True)

		# Add a comment directly to the Interview document so we can retrieve it
		submitter_name = matched_employee if token else frappe.session.user
		score_segments = "".join(
			f" | {label} {scores[k]}/5" for k, label in (("tech_rating", "Tech"), ("comm_rating", "Comm")) if k in scores
		)
		interview.add_comment("Comment", f"Feedback from {submitter_name}: Rating {rating}/5 | {recommendation}{score_segments} | {comments}" + (f" | Conflict explained: {conflict_explanation}" if has_conflict else ""))

		frappe.db.commit()
		return success_response(message="Feedback submitted successfully!")
	except Exception as e:
		# The interview was already marked Cleared above; do not keep that without the feedback.
		frappe.db.rollback()
		return error_response(f"Error submitting feedback: {str(e)}", e)


FEEDBACK_RECOMMENDATIONS = ("Strong Hire", "Pass", "Hold", "Fail", "Strongly Recommend", "Neutral", "Do Not Recommend")


def _get_default_company():
	"""Shared default-company lookup, matching what `onboard_candidate` already used."""
	company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		companies = frappe.get_all("Company")
		company = companies[0].name if companies else None
	return company


def _resolve_designation(job_title):
	"""
	Job Offer/Employee `designation` is a Link field to the Designation doctype.
	Auto-creates the Designation if it doesn't exist yet, and resolves Job Opening ID if passed.
	"""
	if not job_title:
		return None

	# If job_title passed is actually a Job Opening record ID (e.g. HR-OPN-...), resolve the real designation
	if frappe.db.exists("Job Opening", job_title):
		jo = frappe.db.get_value("Job Opening", job_title, ["designation", "job_title"], as_dict=True)
		if jo:
			job_title = jo.designation or jo.job_title or job_title

	if frappe.db.exists("Designation", job_title):
		return job_title
	try:
		new_desig = frappe.new_doc("Designation")
		new_desig.designation_name = job_title
		new_desig.insert(ignore_permissions=True)
		return job_title
	except Exception:
		return None

def _resolve_department(department, company):
	"""Auto-creates Department if it doesn't exist, handling the tree structure implicitly."""
	if not department:
		return None
	if frappe.db.exists("Department", department):
		return department
	
	existing = frappe.db.get_value("Department", {"department_name": department, "company": company}, "name")
	if existing:
		return existing
		
	try:
		new_dept = frappe.new_doc("Department")
		new_dept.department_name = department
		new_dept.company = company
		new_dept.insert(ignore_permissions=True)
		return new_dept.name
	except Exception:
		return None


def _stage_label(doc):
	"""Readable pipeline stage of a candidate, for remembering where they were benched from.
	Uses the same derivation as the Kanban board so "back to <stage>" matches what HR saw."""
	from st_automation.api.pipeline_stage import ACTIVE_STAGES
	labels = dict(ACTIVE_STAGES)
	stage_id = _derived_stage(doc.name)
	if stage_id in labels:
		return labels[stage_id]
	return {"Open": "Applied", "Accepted": "Selected"}.get(doc.status, "Shortlisted")


def _status_for_stage_label(label, fallback_status):
	"""Job Applicant.status that reproduces a pipeline stage label."""
	if label == "Applied":
		return "Open"
	if label in ("Selected", "Offer Sent", "Hired"):
		return "Accepted"
	if label in ("Shortlisted", "Interview Scheduled", "Interview Completed"):
		return "Replied"
	return fallback_status


# (comment prefix, stage the note belongs to, label). The prefix is what the actions above write.
_NOTE_PREFIXES = (
	("Shortlisted by HR.", "Shortlisted", "Shortlisted"),
	("Hiring Decision: SELECTED.", "Selected", "Selected"),
	("Hiring Decision: ON BENCH / TALENT POOL.", "Talent Pool / Bench", "Moved to Talent Pool / Bench"),
	("Reconsidered from Talent Pool / Bench", "Reconsidered", "Reconsidered"),
	("Created from benched application", "Applied", "Created from an earlier application"),
	("Hiring Decision: REJECTED.", "Rejected", "Rejected"),
)


def _parse_note_comment(content):
	"""Turn an HR action comment on a Job Applicant into {stage, label, note}, or None for
	any other comment (system chatter, interview logs, feedback)."""
	text = html.unescape(content or "").strip()
	for prefix, stage, label in _NOTE_PREFIXES:
		if text.startswith(prefix):
			note = text[len(prefix):].strip()
			# Only the actions that write a lead-in word get it removed; a free-text note that
			# happens to start with "Notes:" on another action is kept as typed.
			lead = {"Shortlisted": "Notes:", "Rejected": "Reason:"}.get(stage)
			if lead and note.startswith(lead):
				note = note[len(lead):].strip()
			if stage == "Rejected" and note == "Not specified":
				note = ""
			if stage == "Reconsidered":
				import re
				# "... back to <stage>. <note>"  |  "... for a new role. Copy <id> created in Applied. <note>"
				m = re.match(r"\s*(?:back to (?P<back>[^.]+)\.|for a new role\.(?: Copy \S+ created in Applied\.)?)\s*(?P<note>.*)$", note, re.S)
				if m:
					note = m.group("note").strip()
					if m.group("back"):
						label = f"Reconsidered: back to {m.group('back').strip()}"
					else:
						label = "Reconsidered for a new role"
				else:
					note = note.split("for a new role.", 1)[1].strip() if "for a new role." in note else ""
			elif stage == "Applied":
				# "Created from benched application <id> (reconsidered for a new role). <note>"
				note = note.split(").", 1)[1].strip() if ")." in note else ""
			return {"stage": stage, "label": label, "note": note}
	return None


@frappe.whitelist()
def get_applicant_notes(applicant_id):
	"""Stage-wise notes and decisions for a candidate (HR staff only): the intake note plus
	every note HR typed in the shortlist / select / bench / reconsider / reject dialogs,
	oldest first, each with who wrote it and when."""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response(f"Applicant {applicant_id} does not exist.")
		from st_automation.api.guard import MODULE_ROLES
		if not set(frappe.get_roles()) & MODULE_ROLES["recruitment"]:
			return error_response("You do not have permission to view candidate notes.")

		def person(user):
			return (frappe.db.get_value("User", user, "full_name") if user else None) or user or ""

		entries = []
		app = frappe.db.get_value("Job Applicant", applicant_id, ["notes", "owner", "creation"], as_dict=True)
		if app and (app.notes or "").strip():
			entries.append({"stage": "Applied", "label": "Application note", "note": html.unescape(frappe.utils.strip_html(app.notes)).strip(),
				"by": "Candidate" if app.owner in (None, "Guest") else person(app.owner), "at": app.creation})
		comments = frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Job Applicant", "reference_name": applicant_id, "comment_type": "Comment"},
			fields=["content", "comment_by", "owner", "creation"], order_by="creation asc",
		)
		for c in comments:
			parsed = _parse_note_comment(c.content)
			if parsed:
				parsed.update({"by": person(c.comment_by or c.owner), "at": c.creation})
				entries.append(parsed)
		return success_response(entries)
	except Exception as e:
		return error_response(f"Error loading notes: {str(e)}", e)


@frappe.whitelist()
def record_decision(applicant_id, decision, notes=None, salary_offered=None, designation=None, email_subject=None, email_body=None, job_opening=None):
	"""
	1-Click Decision Engine:
	- Select: moves to Selected, creates draft Job Offer
	- Bench: tags as Talent Pool / Bench
	- Reject: moves to Rejected, sends polite rejection email
	- Reconsider: a benched candidate goes back to the stage they were benched from
	- ReconsiderNew: a benched candidate keeps their old record untouched; a copy starts in Applied for `job_opening`
	"""
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response(f"Applicant {applicant_id} does not exist.")
		if decision in ("Bench", "Reconsider", "ReconsiderNew"):
			ensure_custom_fields_exist()

		doc = frappe.get_doc("Job Applicant", applicant_id)
		email_info = None
		if not doc.applicant_name:
			# Legacy rows saved with an empty name (HTML stripped by Frappe) fail the
			# mandatory check on every save and could never be actioned (BUG-18).
			doc.applicant_name = (doc.email_id or applicant_id).split("@")[0]

		if decision == "Select":
			doc.status = "Accepted"
			doc.talent_pool_tag = "Shortlisted"
			doc.add_comment("Comment", f"Hiring Decision: SELECTED. {notes or ''}")
			doc.save(ignore_permissions=True)

			# Attempt to create draft Job Offer if DocType exists
			# NOTE: this was silently failing for every single Select decision
			# until now — confirmed via Error Log: `status = "Draft"` isn't a
			# valid Job Offer status (only "Awaiting Response"/"Accepted"/
			# "Rejected" are), and free-text job titles that don't exactly
			# match an existing Designation record also threw. Both errors
			# were swallowed by the bare except below, so `Job Offer` count
			# was 0 despite 6 candidates already marked Selected/Hired.
			if frappe.db.exists("DocType", "Job Offer"):
				try:
					offer = frappe.new_doc("Job Offer")
					offer.employee = None
					offer.job_applicant = doc.name
					offer.applicant_name = doc.applicant_name
					offer.applicant_email = doc.email_id
					# job_title holds a Job Opening ID; use that opening's real
					# designation instead of creating a junk "HR-OPN-..." one.
					opening_designation = frappe.db.get_value("Job Opening", doc.job_title, "designation") if doc.job_title else None
					offer.designation = _resolve_designation(designation or opening_designation or doc.job_title)
					offer.company = _get_default_company()
					offer.offer_date = nowdate()
					offer.status = "Awaiting Response"
					offer.candidate_name = doc.applicant_name
					# Same defaults as the Offer Letter form, so the printed letter
					# never shows "None" for these terms.
					offer.training_duration = "6 months"
					offer.training_stipend = "INR 5,000/month"
					offer.salary_range = "INR 10,000 - 15,000/month"
					offer.contract_duration = "24 Months + 6 months of Training"
					offer.reporting_manager = "Mr. Abdul Nasir Mauzam Ali"
					offer.hr_signatory_name = "Muzammil Siddiqui"
					from st_automation.api.offer_letter import DEFAULT_RESPONSIBILITIES  # lazy: avoids circular import
					offer.responsibilities_text = "\n".join(DEFAULT_RESPONSIBILITIES)
					offer.flags.ignore_permissions = True
					offer.flags.ignore_mandatory = True
					offer.insert(ignore_permissions=True)
				except Exception as offer_err:
					frappe.log_error(title="st_automation Offer", message=f"Job offer draft note: {offer_err}")

			message = f"{doc.applicant_name} marked as SELECTED and Job Offer drafted!"

		elif decision == "Bench":
			if doc.status != "Hold":  # benching twice must not overwrite where they came from
				doc.benched_from_stage = _stage_label(doc)
				doc.benched_from_status = _status_for_stage_label(doc.benched_from_stage, doc.status)
			doc.status = "Hold"
			doc.talent_pool_tag = "On Bench"
			doc.add_comment("Comment", f"Hiring Decision: ON BENCH / TALENT POOL. {notes or ''}")
			doc.save(ignore_permissions=True)

			# Previously this was a dead end: candidates sat with status=Hold
			# forever with no notification and no way back into the pipeline.
			# Select and Reject both message the candidate — Bench should too.
			if doc.email_id:
				try:
					subject = f"Update regarding your application for {doc.job_title or 'Position'} — Standard Touch"
					email_body = f"""
					<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
						<p>Dear {doc.applicant_name},</p>
						<p>Thank you for your interest in the <strong>{doc.job_title or 'Position'}</strong> role at Standard Touch.</p>
						<p>We were impressed with your profile, and while we don't have an immediate opening that's the right fit today, we'd like to keep you in mind for upcoming opportunities that match your experience.</p>
						<p>We'll reach out if a suitable role opens up — no action is needed from you right now.</p>
						<hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
						<p style="font-size: 12px; color: #94a3b8;">Standard Touch Recruitment Team</p>
					</div>
					"""
					frappe.sendmail(
						recipients=[doc.email_id],
						cc=get_hr_manager_emails(),
						subject=subject,
						message=email_body,
						now=True
					)
				except Exception as mail_err:
					frappe.log_error(title="st_automation Bench Email", message=f"Bench email note: {mail_err}")

			message = f"{doc.applicant_name} moved to Talent Pool / Bench and notified."

		elif decision == "Reconsider":
			# Back to the stage they were benched from. Interviews, feedback and offers were never
			# touched by benching, so restoring the status restores the derived stage too.
			if doc.status != "Hold":
				return error_response("Only candidates on the bench can be reconsidered.")
			back_status = doc.get("benched_from_status") or "Replied"  # older benched records have no memory: shortlisted
			if back_status not in ("Open", "Replied", "Accepted"):
				back_status = "Replied"
			back_stage = doc.get("benched_from_stage") or "Shortlisted"
			doc.status = back_status
			# Select sets this tag; every other stage has none.
			doc.talent_pool_tag = "Shortlisted" if back_status == "Accepted" else ""
			doc.benched_from_status = ""
			doc.benched_from_stage = ""
			doc.add_comment("Comment", f"Reconsidered from Talent Pool / Bench back to {back_stage}. {notes or ''}")
			doc.save(ignore_permissions=True)
			message = f"{doc.applicant_name} moved back to {back_stage}."

		elif decision == "ReconsiderNew":
			if doc.status != "Hold":
				return error_response("Only candidates on the bench can be reconsidered.")
			if not job_opening or not frappe.db.exists("Job Opening", job_opening):
				return error_response("Please choose the job opening for the new application.")
			opening_status = frappe.db.get_value("Job Opening", job_opening, "status")
			if opening_status == "Closed":
				return error_response("That job opening is closed. Please choose an open one.")
			clash = frappe.db.exists("Job Applicant", {
				"email_id": doc.email_id, "job_title": job_opening, "status": ["not in", ["Rejected", "Hold"]],
			})
			if clash:
				return error_response(f"This candidate already has an active application for that opening ({clash}).")
			new = frappe.copy_doc(doc)
			new.status = "Open"
			new.job_title = job_opening
			new.talent_pool_tag = ""
			new.interview_rating_summary = ""
			new.booking_token = None
			new.booking_token_expiry = None
			new.booked_slot_time = None
			new.benched_from_status = ""
			new.benched_from_stage = ""
			new.reconsidered_from = doc.name
			new.insert(ignore_permissions=True)
			opening_label = (frappe.db.get_value("Job Opening", job_opening, "job_title") or job_opening).replace(").", ") ")
			new.add_comment("Comment", f"Created from benched application {doc.name} (reconsidered for a new role: {opening_label}). {notes or ''}")
			# The old record stays on the bench with its pipeline, interviews and notes untouched.
			doc.add_comment("Comment", f"Reconsidered from Talent Pool / Bench for a new role. Copy {new.name} created in Applied. {notes or ''}")
			message = f"{doc.applicant_name} reconsidered for {opening_label}: a new application {new.name} was created in Applied. The earlier application stays on the bench."
			frappe.db.commit()
			return success_response({
				"applicant_id": applicant_id, "decision": decision, "status": doc.status,
				"new_applicant_id": new.name, "email": None,
			}, message=message)

		elif decision == "Reject":
			doc.status = "Rejected"
			doc.talent_pool_tag = "Rejected"
			doc.add_comment("Comment", f"Hiring Decision: REJECTED. Reason: {notes or 'Not specified'}")
			doc.save(ignore_permissions=True)

			# Send rejection email (subject/body editable from the UI)
			if doc.email_id and email_body is not None:
				try:
					job_label = (frappe.db.get_value("Job Opening", doc.job_title, "job_title") if doc.job_title else None) or doc.job_title
					subject = (email_subject or "").strip() or f"Update regarding your application for {job_label or 'Position'} — Standard Touch"
					body_text = (email_body or "").strip() or _rejection_email_text(doc.applicant_name, job_label)
					frappe.sendmail(
						recipients=[doc.email_id],
						cc=get_hr_manager_emails(),
						subject=subject,
						message=_rejection_email_html(body_text),
						reference_doctype="Job Applicant",
						reference_name=doc.name,
						now=True
					)
					email_info = {"to": doc.email_id, "subject": subject, "body": body_text}
					# sendmail only queues the mail; log a Communication so the
					# candidate profile can show what was sent.
					try:
						frappe.get_doc({
							"doctype": "Communication",
							"communication_type": "Communication",
							"communication_medium": "Email",
							"sent_or_received": "Sent",
							"subject": subject,
							"content": _rejection_email_html(body_text),
							"recipients": doc.email_id,
							"reference_doctype": "Job Applicant",
							"reference_name": doc.name,
							"status": "Linked",
							"delivery_status": "Sent",
						}).insert(ignore_permissions=True)
					except Exception as log_err:
						frappe.log_error(title="st_automation Email Log", message=str(log_err))
				except Exception as mail_err:
					frappe.log_error(title="st_automation Rejection Email", message=f"Rejection email note: {mail_err}")

			message = f"{doc.applicant_name} marked as REJECTED." + (f" Rejection email sent to {doc.email_id}." if email_info else " No rejection email was sent.")

		else:
			return error_response(f"Invalid decision type: {decision}")

		frappe.db.commit()
		return success_response({
			"applicant_id": applicant_id,
			"decision": decision,
			"status": doc.status,
			"email": email_info
		}, message=message)
	except Exception as e:
		return error_response(f"Error recording decision: {str(e)}", e)


@frappe.whitelist()
def quick_add_applicant(applicant_name, email_id, phone_number=None, job_title=None, notes=None, resume_attachment=None):
	"""
	1-Click fast intake form for adding a candidate directly into the pipeline.
	"""
	ensure_custom_fields_exist()
	try:
		if not applicant_name or not email_id:
			return error_response("Candidate Name and Email are required.")
		if not job_title:
			return error_response("Please select a target job opening for this candidate.")

		applicant_name = frappe.utils.strip_html_tags(applicant_name).strip()
		if not applicant_name:
			return error_response("Candidate name contains invalid characters.")
		email_id = email_id.strip()
		if len(applicant_name) > 140:
			return error_response("Name is too long (maximum 140 characters).")
		phone_number = _normalize_phone(phone_number)
		if phone_number is None:
			return error_response("Phone number must be exactly 10 digits.")
		existing = frappe.db.get_value("Job Applicant", {"email_id": email_id}, ["name", "status"], as_dict=True)
		if existing:
			return error_response(f"A candidate with the email {email_id} already exists in the pipeline (status: {existing.status}).")
		if job_title:
			resolved_job = job_title if frappe.db.exists("Job Opening", job_title) else frappe.db.get_value("Job Opening", {"job_title": job_title})
			if not resolved_job:
				return error_response("The selected job opening was not found. Please pick an existing job opening.")
			job_title = resolved_job
		if resume_attachment and not str(resume_attachment).startswith(("/files/", "/private/files/")):
			return error_response("Invalid resume file reference.")

		doc = frappe.new_doc("Job Applicant")
		doc.applicant_name = applicant_name
		doc.email_id = email_id
		doc.phone_number = phone_number or ""
		doc.job_title = job_title or ""
		doc.status = "Open"
		doc.resume_attachment = resume_attachment or ""
		if notes:
			doc.notes = notes

		doc.insert(ignore_permissions=True)
		frappe.db.commit()

		return success_response({
			"name": doc.name,
			"applicant_name": doc.applicant_name,
			"email_id": doc.email_id,
			"job_title": doc.job_title,
			"status": "Applied"
		}, message=f"Candidate {applicant_name} added to pipeline!")
	except Exception as e:
		return error_response(f"Error adding candidate: {str(e)}", e)


@frappe.whitelist()
def create_job_opening(job_title, company, department=None, vacancies=1, publish=0, description=None):
	"""
	Quickly creates a Job Opening from just a title — Job Opening's
	`designation` is a required Link field, so a recruiter typing a free-text
	title (e.g. "Digital Marketing Lead") would normally hit a strict
	Frappe validation error. Reuses `_resolve_designation()` (already backing
	Select/Onboard elsewhere in this file) to auto-create the Designation
	if it doesn't exist yet, matching the same "don't make HR deal with
	ERPNext's strict linking" pattern used throughout this app.
	"""
	try:
		if not job_title or not job_title.strip():
			return error_response("Job title is required.")
		if not company:
			return error_response("Company is required.")

		vac, vac_err = _validate_vacancies(vacancies)
		if vac_err:
			return error_response(vac_err)
		if frappe.db.exists("Job Opening", {"job_title": job_title.strip(), "company": company}):
			return error_response(f"A job opening titled '{job_title.strip()}' already exists for {company}. Edit the existing one or use a different title.")

		designation = _resolve_designation(job_title.strip())
		if not designation:
			return error_response(f"Could not resolve or create a Designation for '{job_title}'.")

		opening = frappe.new_doc("Job Opening")
		opening.job_title = job_title.strip()
		opening.designation = designation
		opening.company = company
		opening.status = "Open"
		opening.vacancies = vac
		opening.publish = 1 if cint(publish) else 0
		if department:
			resolved_dept = _resolve_department(department, company)
			if resolved_dept:
				opening.department = resolved_dept
		if description:
			opening.description = description
		opening.flags.ignore_permissions = True
		opening.flags.ignore_mandatory = True
		opening.insert(ignore_permissions=True)

		frappe.db.commit()
		return success_response(
			{"name": opening.name, "job_title": opening.job_title},
			message=f"Job Opening '{opening.job_title}' created!"
		)
	except Exception as e:
		return error_response(f"Error creating job opening: {str(e)}", e)


def _validate_vacancies(vacancies):
	"""Returns (int_value, error_message). Vacancies must be a whole number 1-1000."""
	if vacancies is None or str(vacancies).strip() == "":
		return 1, None
	try:
		vac = int(str(vacancies).strip())
	except (ValueError, TypeError):
		return None, "Vacancies must be a whole number."
	if vac < 1 or vac > 1000:
		return None, "Vacancies must be between 1 and 1000."
	return vac, None


@frappe.whitelist()
def update_job_opening(job_name=None, job_opening_id=None, job_title=None, department=None, vacancies=None, publish=None, status=None, description=None):
	"""Edits an existing Job Opening (title, department, vacancies, status, visibility)."""
	try:
		target_id = job_name or job_opening_id
		if not target_id or not frappe.db.exists("Job Opening", target_id):
			return error_response("Job Opening not found.")
		doc = frappe.get_doc("Job Opening", target_id)

		if job_title is not None:
			title = job_title.strip()
			if not title:
				return error_response("Job title is required.")
			if title != doc.job_title:
				if frappe.db.exists("Job Opening", {"job_title": title, "company": doc.company, "name": ["!=", doc.name]}):
					return error_response(f"Another job opening titled '{title}' already exists for {doc.company}.")
				if doc.designation == doc.job_title:
					doc.designation = _resolve_designation(title) or doc.designation
				doc.job_title = title
		if vacancies is not None:
			vac, vac_err = _validate_vacancies(vacancies)
			if vac_err:
				return error_response(vac_err)
			doc.vacancies = vac
		if publish is not None:
			doc.publish = 1 if cint(publish) else 0
		if status is not None:
			if status not in ("Open", "Closed"):
				return error_response("Status must be Open or Closed.")
			doc.status = status
		if department is not None:
			if department:
				resolved = _resolve_department(department, doc.company)
				if resolved:
					doc.department = resolved
			else:
				doc.department = None
		if description is not None:
			doc.description = description

		doc.flags.ignore_permissions = True
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		return success_response({"name": doc.name, "job_title": doc.job_title}, message=f"Job Opening '{doc.job_title}' updated!")
	except Exception as e:
		return error_response(f"Error updating job opening: {str(e)}", e)


@frappe.whitelist()
def get_job_openings(company=None):
	"""Returns all job openings with applicant counts, optionally filtered by company."""
	try:
		filters = {}
		if company:
			filters["company"] = company

		openings = frappe.get_all(
			"Job Opening",
			filters=filters,
			fields=["name", "job_title", "status", "designation", "department", "vacancies", "publish", "description"],
			order_by="creation desc"
		)

		for job in openings:
			job["applicant_count"] = frappe.db.count("Job Applicant", {"job_title": job.name})

		return success_response({"job_openings": openings})
	except Exception as e:
		return error_response("Error loading job openings", e)


@frappe.whitelist()
def get_departments(company=None):
	"""Returns a list of all department names, optionally filtered by company."""
	try:
		filters = {}
		if company:
			filters["company"] = company
		departments = frappe.get_all("Department", filters=filters, pluck="name")
		return success_response({"departments": departments})
	except Exception as e:
		return error_response("Error loading departments", e)


@frappe.whitelist()
def toggle_job_opening(job_opening_id, publish):
	"""Toggles publish status of a job opening in 1 click."""
	try:
		doc = frappe.get_doc("Job Opening", job_opening_id)
		doc.publish = 1 if publish else 0
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		return success_response(message=f"Job Opening status updated!")
	except Exception as e:
		return error_response("Error updating job opening", e)


@frappe.whitelist()
def send_offer_letter(applicant_id, file_url=None, subject=None, message=None):
	"""
	Emails the candidate the offer letter HR uploads from their own machine
	(via Frappe's standard `/api/method/upload_file`, then this endpoint
	attaches that exact File record — no auto-generated PDF; the file HR
	picked is what gets sent, always). Sent with `reference_doctype`/
	`reference_name` pointing at the Job Offer record — this is standard
	Frappe email threading, not custom sync code: the "ST HR" Email Account
	already has both incoming and outgoing enabled on this site, so when the
	candidate hits Reply in Gmail, Frappe's own scheduled mail-fetch job
	picks up the reply and automatically threads it onto that Job Offer's
	Communication timeline in ERPNext. No new email credentials needed.
	"""
	try:
		if not file_url:
			offer_name_existing = frappe.db.get_value("Job Offer", {"job_applicant": applicant_id})
			if offer_name_existing:
				file_url = frappe.db.get_value("File", {"attached_to_doctype": "Job Offer", "attached_to_name": offer_name_existing}, "file_url")
			# Never fall back to the candidate's resume: it is not an offer letter.

		if not file_url:
			return error_response("Please upload or select an offer letter file before sending.")

		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response(f"Applicant {applicant_id} does not exist.")

		app_doc = frappe.get_doc("Job Applicant", applicant_id)
		if app_doc.status != "Accepted":
			return error_response("Candidate must be Selected before an offer letter can be sent.")

		if not app_doc.email_id:
			return error_response("This candidate has no email address on file.")

		file_name = frappe.db.get_value("File", {"file_url": file_url}, "name")
		if not file_name:
			return error_response("Could not find the uploaded file — please try uploading it again.")

		offer_name = frappe.db.get_value("Job Offer", {"job_applicant": applicant_id})
		if offer_name:
			offer = frappe.get_doc("Job Offer", offer_name)
		else:
			# The Select decision's Job Offer creation can itself fail (e.g.
			# an unresolvable Designation) — create one now instead of
			# leaving the HR admin at a dead end with nothing to send.
			offer = frappe.new_doc("Job Offer")
			offer.employee = None
			offer.job_applicant = app_doc.name
			offer.applicant_name = app_doc.applicant_name
			offer.applicant_email = app_doc.email_id
			offer.designation = _resolve_designation(app_doc.job_title)
			offer.company = _get_default_company()
			offer.offer_date = nowdate()
			offer.status = "Awaiting Response"
			offer.flags.ignore_permissions = True
			offer.flags.ignore_mandatory = True
			offer.insert(ignore_permissions=True)

		# Attach the uploaded File record directly (by `fid`) — Frappe reads
		# and includes its actual bytes, so this is the real file HR chose,
		# not a generated stand-in.
		attachments = [{"fid": file_name}]
		# Also link the file to this Job Offer so it shows up on the
		# document itself, not just buried in the sent email.
		# Identical file content is stored once, so this File row may already belong to
		# another record (e.g. a candidate's resume). Never move it: deleting the offer
		# later would take that record's file with it. Give the offer its own row instead.
		fdoc = frappe.db.get_value("File", file_name, ["attached_to_doctype", "attached_to_name", "file_url", "file_name", "is_private"], as_dict=True)
		if not fdoc.attached_to_name:
			frappe.db.set_value("File", file_name, {"attached_to_doctype": "Job Offer", "attached_to_name": offer.name})
		elif (fdoc.attached_to_doctype, fdoc.attached_to_name) != ("Job Offer", offer.name):
			frappe.get_doc({
				"doctype": "File", "file_url": fdoc.file_url, "file_name": fdoc.file_name, "is_private": fdoc.is_private,
				"attached_to_doctype": "Job Offer", "attached_to_name": offer.name,
			}).insert(ignore_permissions=True)

		# HRMS keeps a draft Job Offer at status "Draft" whatever is set on it, and the
		# pipeline only counts an offer as sent once it is out of Draft. Submit it first,
		# as HR would before sending, so "Offer Sent" is reached after the email goes.
		if offer.docstatus == 0:
			offer.flags.ignore_permissions = True
			offer.flags.ignore_mandatory = True
			offer.submit()

		role_label = offer.designation or app_doc.job_title or "this role"
		email_subject = subject.strip() if (subject and subject.strip()) else f"Offer of Employment — {role_label} at Standard Touch"
		
		if message and message.strip():
			clean_body = message.strip()
			if "<p>" not in clean_body and "<div>" not in clean_body:
				formatted = clean_body.replace("\r\n", "\n").replace("\n\n", "</p><p>").replace("\n", "<br/>")
				email_body = f"""<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;"><p>{formatted}</p><hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" /><p style="font-size: 12px; color: #94a3b8;">Standard Touch Recruitment Team</p></div>"""
			else:
				email_body = clean_body
		else:
			email_body = f"""
			<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
				<p>Dear {app_doc.applicant_name},</p>
				<p>Congratulations! We're delighted to offer you the position of <strong>{role_label}</strong> at Standard Touch.</p>
				<p>Please find your formal offer letter attached to this email. Simply reply directly to this email to let us know if you accept, or if you have any questions about the offer.</p>
				<p style="background-color: #f8fafc; padding: 12px; border-left: 4px solid #ef4444; margin: 20px 0;">
					<strong>Note:</strong> This offer is valid for <strong>72 hours</strong> from the time of this email. We kindly request your response within this timeframe.
				</p>
				<p>We're looking forward to hearing from you!</p>
				<hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
				<p style="font-size: 12px; color: #94a3b8;">Standard Touch Recruitment Team</p>
			</div>
			"""

		# A double click (or a second tab) must not email the candidate twice.
		if frappe.db.exists("Email Queue", {
			"reference_doctype": "Job Offer", "reference_name": offer.name,
			"creation": [">", add_to_date(now_datetime(), seconds=-15)],
		}):
			return error_response("An offer email for this candidate was sent a few seconds ago. Check the Emails Sent list before sending again.")

		frappe.sendmail(
			recipients=[app_doc.email_id],
			cc=get_hr_manager_emails(),
			subject=email_subject,
			message=email_body,
			attachments=attachments,
			reference_doctype="Job Offer",
			reference_name=offer.name,
			now=True,
		)

		# db_set skips validation: the email is already queued, so a missing field on the
		# offer (e.g. an empty designation) must not turn a sent email into an error.
		offer.db_set("status", "Awaiting Response")

		# One Communication on the Job Applicant keeps the sent email in the history
		# after Frappe purges the Email Queue. (It used to log a second one on the Job
		# Offer too, which showed the same offer three times with the queue row.)
		for ref_dt, ref_dn in [("Job Applicant", app_doc.name)]:
			try:
				frappe.get_doc({
					"doctype": "Communication",
					"communication_type": "Communication",
					"communication_medium": "Email",
					"sent_or_received": "Sent",
					"subject": email_subject,
					"content": email_body,
					"sender": frappe.session.user,
					"recipients": app_doc.email_id,
					"reference_doctype": ref_dt,
					"reference_name": ref_dn,
				}).insert(ignore_permissions=True)
			except Exception as comm_err:
				frappe.log_error(title="st_automation Communication", message=f"Failed to log offer letter email ({ref_dt}): {comm_err}")

		app_doc.add_comment("Comment", f"Offer letter emailed to {app_doc.email_id}.")

		frappe.db.commit()
		return success_response({
			"applicant_id": applicant_id,
			"job_offer": offer.name,
		}, message=f"Offer letter sent to {app_doc.applicant_name}! Their reply will appear on the Job Offer's timeline in ERPNext.")
	except Exception as e:
		return error_response(f"Error sending offer letter: {str(e)}", e)


ONBOARD_ROLES = {"System Manager", "HR Manager", "HR User", "Payroll Manager"}
CONTRACT_EXT = (".pdf", ".doc", ".docx", ".png", ".jpg", ".jpeg")


def _accepted_offer(applicant_id):
	"""Name of the candidate's accepted, non-cancelled Job Offer, or None."""
	return frappe.db.get_value(
		"Job Offer", {"job_applicant": applicant_id, "status": "Accepted", "docstatus": ["!=", 2]}, "name", order_by="creation desc"
	)


def onboarding_flags(assign_leaves=1, create_user=1, assign_department=1, leave_policy=None):
	"""The three optional onboarding steps; all on unless the caller turns them off."""
	return {
		"assign_leaves": bool(frappe.utils.cint(assign_leaves)),
		"create_user": bool(frappe.utils.cint(create_user)),
		"assign_department": bool(frappe.utils.cint(assign_department)),
		"leave_policy": (leave_policy or "").strip() or None,
	}


def _leave_policies():
	"""Submitted leave policies, newest first. Newest is the default: older ones are last year's."""
	return frappe.get_all("Leave Policy", filters={"docstatus": 1}, pluck="name", order_by="creation desc")


def _opening_department(job_opening):
	if not job_opening or not frappe.db.exists("Job Opening", job_opening):
		return None
	dept = frappe.db.get_value("Job Opening", job_opening, "department")
	return dept if dept and frappe.db.exists("Department", dept) else None


@frappe.whitelist()
def get_onboarding_options(applicant_id=None, offer_name=None):
	"""What the onboarding dialog needs: the department the job opening implies, the leave policies, and whether a user already exists."""
	frappe.only_for(ONBOARD_ROLES | {"Administrator"})
	if not applicant_id and offer_name:
		applicant_id = frappe.db.get_value("Job Offer", offer_name, "job_applicant")
	if not applicant_id or not frappe.db.exists("Job Applicant", applicant_id):
		return error_response("Candidate not found.")
	a = frappe.db.get_value("Job Applicant", applicant_id, ["email_id", "job_title"], as_dict=True)
	policies = _leave_policies()
	return success_response({
		"department": _opening_department(a.job_title),
		"leave_policies": policies,
		"default_leave_policy": policies[0] if policies else None,
		"user_exists": bool(a.email_id and frappe.db.exists("User", a.email_id)),
		"email": a.email_id,
	})


def _assign_leaves(emp, leave_policy):
	"""Create and submit a Leave Policy Assignment. Returns a warning string or None."""
	policies = _leave_policies()
	policy = leave_policy or (policies[0] if policies else None)
	if not policy:
		return "No leave policy exists, so no leaves were assigned."
	if policy not in policies:
		return f"Leave policy {policy} is not available, so no leaves were assigned."
	period = frappe.db.get_value(
		"Leave Period",
		{"is_active": 1, "company": emp.company, "from_date": ["<=", emp.date_of_joining], "to_date": [">=", emp.date_of_joining]},
		"name",
	)
	lpa = frappe.new_doc("Leave Policy Assignment")
	lpa.employee = emp.name
	lpa.company = emp.company
	lpa.leave_policy = policy
	if period:
		lpa.assignment_based_on = "Leave Period"
		lpa.leave_period = period
		lpa.effective_from, lpa.effective_to = frappe.db.get_value("Leave Period", period, ["from_date", "to_date"])
	else:
		# Same window HRMS picks when there is no period: from joining date for a year.
		lpa.effective_from = emp.date_of_joining
		lpa.effective_to = frappe.utils.get_last_day(frappe.utils.add_months(emp.date_of_joining, 12))
	lpa.insert(ignore_permissions=True)
	lpa.submit()
	return None


def _create_user(emp):
	"""Create (or reuse) the login User for the employee and link it. Returns a warning string or None."""
	email = emp.company_email or emp.personal_email
	if not email:
		return "The candidate has no email address, so no user was created."
	new_user = None
	if frappe.db.exists("User", email):
		taken = frappe.db.get_value("Employee", {"user_id": email, "name": ["!=", emp.name]}, "name")
		if taken:
			return f"User {email} already belongs to employee {taken}, so it was not linked."
		user_name = email
	else:
		user = frappe.get_doc({
			"doctype": "User", "email": email, "first_name": emp.first_name, "last_name": emp.last_name,
			"send_welcome_email": 0, "enabled": 1, "user_type": "System User",
		})
		user.flags.ignore_permissions = True
		user.insert(ignore_permissions=True)
		user_name = user.name
		new_user = user
	# A direct write: a full save re-runs HRMS onboarding validation that can reject an employee that was just created.
	frappe.db.set_value("Employee", emp.name, "user_id", user_name)
	emp.user_id = user_name
	user_doc = new_user or frappe.get_doc("User", user_name)
	# ERPNext drops the Employee role from a user no employee points to yet, so add it after linking.
	user_doc.add_roles("Employee")
	frappe.permissions.add_user_permission("Employee", emp.name, user_name, ignore_permissions=True)
	return None


def _apply_onboarding_steps(emp, flags):
	"""Optional steps run after the employee exists. One failing never undoes the employee: each reports a warning."""
	warnings = []
	for enabled, step, label in ((flags["create_user"], lambda: _create_user(emp), "User"),
		(flags["assign_leaves"], lambda: _assign_leaves(emp, flags["leave_policy"]), "Leaves")):
		if not enabled:
			continue
		try:
			warn = step()
		except Exception as e:
			frappe.db.rollback()
			frappe.log_error(title="st_automation onboarding", message=f"{label} step failed for {emp.name}: {e}")
			warn = f"{label} step failed: {str(e)[:140]}"
		if warn:
			warnings.append(warn)
		else:
			frappe.db.commit()
	return warnings


def _contract_file_problem(applicant_id, file_url):
	"""Why this file cannot be the signed contract of this candidate, or None when it can."""
	if not file_url or not str(file_url).startswith(("/files/", "/private/files/")) or not str(file_url).lower().endswith(CONTRACT_EXT):
		return "Please upload a PDF, Word document or image."
	# Identical content is stored once, so several File rows can share one url: any row of this candidate's, or an unattached one, will do.
	rows = frappe.get_all("File", filters={"file_url": file_url}, fields=["attached_to_doctype", "attached_to_name"])
	if not any(not r.attached_to_name or (r.attached_to_doctype, r.attached_to_name) == ("Job Applicant", applicant_id) for r in rows):
		return "That file does not exist or belongs to another record."
	return None


def _save_signed_contract(applicant_id, file_url):
	if not frappe.db.has_column("Job Applicant", "signed_contract"):
		ensure_custom_fields_exist()  # created by migrate; self-heal if it has not run yet
	frappe.db.set_value("Job Applicant", applicant_id, "signed_contract", file_url)


@frappe.whitelist()
def attach_signed_contract(applicant_id, file_url):
	"""Attach the signed contract (optional) once the candidate's offer is accepted."""
	try:
		frappe.only_for(ONBOARD_ROLES | {"Administrator"})
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		if not _accepted_offer(applicant_id):
			return error_response("The signed contract can be added once the candidate has accepted an offer.")
		problem = _contract_file_problem(applicant_id, file_url)
		if problem:
			return error_response(problem)
		_save_signed_contract(applicant_id, file_url)
		frappe.db.commit()
		return success_response({"signed_contract": file_url}, message="Signed contract saved.")
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response("Error saving the signed contract", e)


@frappe.whitelist()
def accept_offer(offer_name, file_url=None):
	"""The candidate accepted the offer. Marks it Accepted and, if HR has the signed contract, keeps it, in one step.
	A bad file stops the whole thing, so an offer is never accepted with a contract that was silently dropped."""
	try:
		frappe.only_for(ONBOARD_ROLES | {"Administrator"})
		if not frappe.db.exists("Job Offer", offer_name):
			return error_response("Offer not found.")
		offer = frappe.get_doc("Job Offer", offer_name)
		applicant_id = offer.job_applicant
		if offer.status == "Accepted":
			return error_response("This offer is already accepted.")
		if offer.status == "Rejected":
			return error_response("This offer was declined. If the candidate changed their mind, set it back to Awaiting Response first, then accept it.")
		if offer.docstatus != 1:
			return error_response("This offer is still a draft. Send it first.")
		if not applicant_id or not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("The offer is not linked to a candidate.")
		if file_url:
			problem = _contract_file_problem(applicant_id, file_url)
			if problem:
				return error_response(problem)
		offer.status = "Accepted"
		offer.flags.ignore_permissions = True
		offer.save(ignore_permissions=True)
		if file_url:
			_save_signed_contract(applicant_id, file_url)
		frappe.db.commit()
		msg = "Offer marked as accepted" + (" and the signed contract was saved." if file_url else ".")
		return success_response({"offer_name": offer_name, "status": "Accepted", "signed_contract": file_url or None}, message=msg)
	except frappe.PermissionError:
		raise
	except Exception as e:
		frappe.db.rollback()
		return error_response("Error accepting the offer", e)


@frappe.whitelist()
def remove_signed_contract(applicant_id):
	try:
		frappe.only_for(ONBOARD_ROLES | {"Administrator"})
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response("Candidate not found.")
		frappe.db.set_value("Job Applicant", applicant_id, "signed_contract", None)
		frappe.db.commit()
		return success_response(message="Signed contract removed.")
	except frappe.PermissionError:
		raise
	except Exception as e:
		return error_response("Error removing the signed contract", e)


@frappe.whitelist()
def onboard_candidate(applicant_id, assign_leaves=1, create_user=1, assign_department=1, leave_policy=None):
	"""Converts a Job Applicant into an Employee record in ERPNext."""
	roles = frappe.get_roles(frappe.session.user)
	if frappe.session.user != "Administrator" and not set(roles) & {"System Manager", "HR Manager", "HR User", "Payroll Manager"}:
		frappe.throw("You do not have permission to perform this action.", frappe.PermissionError)
	try:
		if not frappe.db.exists("Job Applicant", applicant_id):
			return error_response(f"Applicant {applicant_id} does not exist.")

		app_doc = frappe.get_doc("Job Applicant", applicant_id)

		# Check if Employee already exists for this email or job_applicant
		existing = None
		if app_doc.email_id:
			existing = frappe.db.get_value("Employee", {"personal_email": app_doc.email_id}, "name")
			if not existing:
				existing = frappe.db.get_value("Employee", {"company_email": app_doc.email_id}, "name")
		if not existing:
			existing = frappe.db.get_value("Employee", {"job_applicant": applicant_id}, "name")

		if existing:
			# Link to Job Offer if exists
			if app_doc.email_id and frappe.db.exists("Job Offer", {"applicant_email": app_doc.email_id}):
				frappe.db.set_value("Job Offer", {"applicant_email": app_doc.email_id}, "employee", existing)
			app_doc.status = "Accepted"
			app_doc.save(ignore_permissions=True)
			frappe.db.commit()
			return success_response({
				"employee": existing,
				"applicant_id": applicant_id,
				"already_existed": True
			}, message=f"Candidate is already onboarded as Employee {existing}!")

		# Hiring follows an accepted offer.
		if not _accepted_offer(applicant_id):
			return error_response("Onboarding is available once the candidate has accepted an offer (the Offer Accepted stage).")
		flags = onboarding_flags(assign_leaves, create_user, assign_department, leave_policy)

		# Create Employee
		emp = frappe.new_doc("Employee")
		candidate_name = (app_doc.applicant_name or "Employee").strip()
		parts = candidate_name.split(" ", 1)
		emp.first_name = parts[0]
		if len(parts) > 1:
			emp.last_name = parts[1]
		emp.employee_name = candidate_name
		if app_doc.email_id:
			emp.personal_email = app_doc.email_id
		emp.status = "Active"
		emp.date_of_joining = nowdate()

		emp.designation = _resolve_designation(app_doc.job_title)
		if flags["assign_department"]:
			emp.department = _opening_department(app_doc.job_title)

		emp.company = _get_default_company()
		emp.job_applicant = applicant_id

		emp.flags.ignore_mandatory = True

		# Universally bypass permissions for this block
		frappe.flags.ignore_permissions = True
		try:
			emp.insert(ignore_permissions=True)
			frappe.db.commit()
		finally:
			frappe.flags.ignore_permissions = False

		# Link to Job Offer if exists
		if app_doc.email_id and frappe.db.exists("Job Offer", {"applicant_email": app_doc.email_id}):
			frappe.db.set_value("Job Offer", {"applicant_email": app_doc.email_id}, "employee", emp.name)

		app_doc.reload()
		app_doc.status = "Accepted"
		app_doc.save(ignore_permissions=True)
		frappe.db.commit()

		warnings = _apply_onboarding_steps(emp, flags)
		message = f"Successfully onboarded {app_doc.applicant_name} as Employee {emp.name} in ERPNext!"
		if warnings:
			message += " Note: " + " ".join(warnings)
		return success_response({
			"employee": emp.name,
			"applicant_id": applicant_id,
			"warnings": warnings,
		}, message=message)
	except Exception as e:
		return error_response(f"Failed to onboard candidate: {str(e)}", e)

@frappe.whitelist(allow_guest=True)
def get_active_jobs():
	"""Returns published Job Openings for the public careers page."""
	try:
		jobs = frappe.get_all(
			"Job Opening",
			filters={"publish": 1, "status": "Open"},
			fields=["name", "job_title", "department", "company", "description", "route"],
			order_by="creation desc"
		)
		return success_response(jobs)
	except Exception as e:
		return error_response(f"Failed to fetch jobs: {str(e)}", e)


ALLOWED_RESUME_EXT = (".pdf", ".doc", ".docx")
MAX_RESUME_BYTES = 5 * 1024 * 1024


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=20, seconds=600)
def submit_job_application(job_title, applicant_name, email_id, phone_number=None, cover_letter=None, resume_base64=None, resume_name=None):
	"""Creates a Job Applicant from the public careers page."""
	try:
		import base64
		import os
		from frappe.utils import validate_email_address

		# Frappe strips HTML from names and would leave an empty, unactionable one (BUG-18).
		applicant_name = frappe.utils.strip_html_tags(applicant_name or "").strip()
		email_id = (email_id or "").strip()
		if not applicant_name or not email_id:
			return error_response("Name and email are required (names cannot contain HTML).")
		if len(applicant_name) > 140:
			return error_response("Name is too long (maximum 140 characters).")
		if not validate_email_address(email_id):
			return error_response("Please enter a valid email address.")
		if phone_number:
			import re
			phone_number = str(phone_number).strip()
			if not re.fullmatch(r"\+?[\d\s().-]{7,20}", phone_number) or not 7 <= len(re.sub(r"\D", "", phone_number)) <= 15:
				return error_response("Please enter a valid phone number.")

		# The position must exist, be published and still be open.
		job = frappe.db.get_value("Job Opening", job_title, ["name", "publish", "status"], as_dict=True) if job_title else None
		if not job or not job.publish or job.status != "Open":
			return error_response("This position is no longer accepting applications.")

		if frappe.db.exists("Job Applicant", {"email_id": email_id, "job_title": job.name}):
			return error_response("You have already applied for this position with this email address.")
		job_display = frappe.utils.escape_html(frappe.db.get_value("Job Opening", job.name, "job_title") or "Open Role")

		# Validate the resume BEFORE creating anything, so a bad file never
		# leaves a half-created application behind.
		file_content = None
		safe_name = None
		if resume_base64 and resume_name:
			safe_name = os.path.basename(str(resume_name)).strip()
			if not safe_name or safe_name != str(resume_name).strip():
				return error_response("Invalid file name.")
			if not safe_name.lower().endswith(ALLOWED_RESUME_EXT):
				return error_response("Resume must be a PDF, DOC or DOCX file.")
			payload = resume_base64.split(",", 1)[1] if "," in resume_base64 else resume_base64
			if len(payload) > int(MAX_RESUME_BYTES * 1.4):
				return error_response("Resume must be 5MB or smaller.")
			try:
				file_content = base64.b64decode(payload)
			except Exception:
				return error_response("The resume file could not be read. Please upload it again.")
			if len(file_content) > MAX_RESUME_BYTES:
				return error_response("Resume must be 5MB or smaller.")
			if not file_content:
				return error_response("The resume file is empty. Please upload a valid PDF, DOC or DOCX file.")

		app = frappe.new_doc("Job Applicant")
		app.job_title = job.name
		app.applicant_name = applicant_name
		app.email_id = email_id
		app.phone_number = phone_number
		app.cover_letter = cover_letter
		app.status = "Open"

		# Ensure source exists or leave empty
		# The doctype is "Job Applicant Source"; the old "Source" name raised a hidden
		# "DocType Source not found" message on every application (BUG-17).
		for src in ("Careers Website", "Website Listing"):
			if frappe.db.exists("Job Applicant Source", src):
				app.source = src
				break

		app.flags.ignore_permissions = True
		app.flags.ignore_mandatory = True
		app.insert(ignore_permissions=True)
		frappe.db.commit()

		# Process file upload if present
		if file_content is not None:
			from frappe.utils.file_manager import save_file
			# Guests may not create private files (frappe raises PermissionError), so
			# the resume never attached for public applicants. The file has already
			# been type/size checked above; elevate only for this single save.
			previous_user = frappe.session.user
			try:
				frappe.set_user("Administrator")
				saved_file = save_file(
					fname=safe_name,
					content=file_content,
					dt="Job Applicant",
					dn=app.name,
					folder="Home/Attachments",
					is_private=0
				)
			except Exception:
				err_trace = frappe.get_traceback()
				frappe.db.rollback()
				frappe.log_error(title="Careers resume upload failed", message=err_trace)
				frappe.delete_doc("Job Applicant", app.name, ignore_permissions=True, force=True)
				frappe.db.commit()
				frappe.set_user(previous_user)
				return error_response("The resume file looks corrupted or is not a valid document. Please upload a valid PDF, DOC or DOCX file.")
			finally:
				frappe.set_user(previous_user)
			app.resume_attachment = saved_file.file_url
			app.save(ignore_permissions=True)
			frappe.db.commit()

		# Send application acknowledgement to applicant and CC HR Managers
		if email_id:
			try:
				ack_subject = f"Application Received: {job_display} — Standard Touch"
				ack_message = f"""
				<div style="font-family: Arial, sans-serif; line-height: 1.6; color: #1e293b; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
					<h2 style="color: #ef4444; margin-top: 0;">Application Received</h2>
					<p>Dear {frappe.utils.escape_html(applicant_name)},</p>
					<p>Thank you for applying for the position of <strong>{job_display}</strong> at Standard Touch.</p>
					<p>We have successfully received your application and resume. Our recruitment team is currently reviewing profiles and will contact you if your qualifications match our current requirements.</p>
					<div style="background-color: #f8fafc; padding: 14px; border-radius: 6px; margin: 18px 0; border-left: 4px solid #ef4444;">
						<p style="margin: 0; font-size: 13px; color: #475569;">Application Reference ID: <strong>{app.name}</strong></p>
					</div>
					<hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
					<p style="font-size: 12px; color: #94a3b8;">Standard Touch HR Operations Team</p>
				</div>
				"""
				frappe.sendmail(
					recipients=[email_id],
					cc=get_hr_manager_emails(),
					subject=ack_subject,
					message=ack_message,
					now=True
				)
			except Exception as mail_err:
				frappe.log_error(title="st_automation App Ack Email", message=f"Application ack email note: {mail_err}")

		return success_response({"applicant_id": app.name}, message="Application submitted successfully!")
	except Exception as e:
		return error_response(f"Failed to submit application: {str(e)}", e)


@frappe.whitelist()
def delete_job_opening(job_name):
	"""Deletes a Job Opening"""
	try:
		frappe.delete_doc("Job Opening", job_name)
		return success_response(message="Job Opening deleted successfully")
	except Exception as e:
		return error_response(f"Failed to delete Job Opening: {str(e)}", e)
