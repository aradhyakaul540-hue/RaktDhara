"""
Blueprint for coordinator-only Insights (Feature 1: Demand Forecasting).
Uses the existing `session["admin"]` check.
"""

from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for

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

    return render_template(
        "insights.html",
        forecast=forecast,
        components=config.VALID_COMPONENTS,
        active_component=component,
        camp_suggestions=camp_suggestions,
    )


@insights_bp.route("/admin/insights/data")
def admin_insights_data():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))

    component = (request.args.get("component") or "WHOLE_BLOOD").strip().upper()
    if component not in config.VALID_COMPONENTS:
        component = "WHOLE_BLOOD"
    return jsonify(forecasting_mod.forecast_demand_vs_supply(component=component))
