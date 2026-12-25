"""
Blueprint for coordinator-only Insights (Feature 1: Demand Forecasting).
Uses the existing `session["admin"]` check.
"""

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

import camps as camps_mod
import config
import forecasting as forecasting_mod

insights_bp = Blueprint("insights", __name__)


@insights_bp.route("/admin/insights")
def admin_insights():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))

    component = (request.args.get("component") or "WHOLE_BLOOD").strip().upper()
    if component not in config.VALID_COMPONENTS:
        component = "WHOLE_BLOOD"

    forecast = forecasting_mod.forecast_demand_vs_supply(component=component)
    camp_suggestions = camps_mod.suggest_camps(top_n=6)
    created_map = camps_mod.list_created_camp_slots()
    for s in camp_suggestions:
        s["created_slots"] = created_map.get((s["place"] or "").strip().lower(), [])

    return render_template(
        "insights.html",
        forecast=forecast,
        components=config.VALID_COMPONENTS,
        active_component=component,
        camp_suggestions=camp_suggestions,
    )


@insights_bp.route("/admin/insights/create_camp_slot", methods=["POST"])
def create_camp_slot():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))

    place = (request.form.get("place") or "").strip()
    start_time = (request.form.get("start_time") or "").strip()
    try:
        capacity = int(request.form.get("capacity") or 0)
    except (TypeError, ValueError):
        capacity = 0

    res = camps_mod.create_camp_slot_from_suggestion(place=place, start_time=start_time, capacity=capacity)
    if res["ok"]:
        flash(
            f"Camp slot created for {res['place']} on {res['start_time']} (Code: {res['camp_code']}).",
            "success",
        )
        return redirect(url_for("insights.admin_insights", created_camp=res["camp_code"]))

    if res["error"] == "duplicate_place_date":
        flash(f"Blocked duplicate: a slot already exists for '{place}' on that date.", "warning")
    else:
        flash(f"Could not create camp slot ({res['error']}). Please check place, time, and capacity.", "danger")
    return redirect(url_for("insights.admin_insights"))


@insights_bp.route("/admin/insights/data")
def admin_insights_data():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))

    component = (request.args.get("component") or "WHOLE_BLOOD").strip().upper()
    if component not in config.VALID_COMPONENTS:
        component = "WHOLE_BLOOD"
    return jsonify(forecasting_mod.forecast_demand_vs_supply(component=component))
