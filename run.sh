#!/bin/bash
# RCA Agent Launcher

cd "$(dirname "$0")"
uv run python rca_agents/rca_agent.py
