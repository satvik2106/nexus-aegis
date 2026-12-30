"""A2A-style agent card so other agents can discover what NEXUS AEGIS offers.

This publishes the card only. Tasks are started through the documented REST API
(POST /api/v1/incidents/{id}/runs) or the MCP tools; the A2A JSON-RPC task protocol is not implemented.
"""

from fastapi import APIRouter

from app.agents.tools import REGISTRY
from app.core.config import get_settings

router = APIRouter(tags=["a2a"])


@router.get("/.well-known/agent-card.json")
async def agent_card():
    base = get_settings().public_url.rstrip("/")
    return {
        "name": "NEXUS AEGIS Incident Investigator",
        "description": "Multi-agent incident investigation for a simulated environment: evidence gathering, "
                       "root-cause ranking, cited runbook guidance and approval-gated remediation.",
        "url": f"{base}/api/v1",
        "version": "0.3.0",
        "provider": {"organization": "NEXUS AEGIS (local demo)"},
        "capabilities": {"streaming": False, "pushNotifications": False},
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
        "security": [{"bearer": []}],
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "skills": [
            {"id": "investigate_incident", "name": "Investigate incident",
             "description": "Runs the nine-agent investigation for an incident and returns ranked hypotheses.",
             "tags": ["incident", "root-cause"]},
            {"id": "answer_followup", "name": "Answer follow-up question",
             "description": "Answers a question about an incident with cited evidence.", "tags": ["rag"]},
        ],
        "mcp": {"endpoint": f"{base}/mcp", "tools": sorted(REGISTRY)},
    }
