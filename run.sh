#!/bin/bash
# RCA Agent Launcher

cd "$(dirname "$0")"
source venv/bin/activate
python rca_agents/rca_agent.py
