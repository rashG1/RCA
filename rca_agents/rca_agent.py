#!/usr/bin/env python3
"""
RCA Agent - Root Cause Analysis Agent with OpenCode Integration

Main entry point for RCA Agent CLI.
Analyzes code errors, traces bugs, and provides root cause analysis.

Usage:
    python rca_agents/rca_agent.py
"""
import os
import sys
import logging
from dotenv import load_dotenv

# Set log level to WARNING to hide debug logs
os.environ['AK_LOG_LEVEL'] = 'WARNING'
logging.basicConfig(level=logging.WARNING)

# Disable verbose logging from openai and httpcore
logging.getLogger('openai').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('asyncio').setLevel(logging.WARNING)

# Load environment variables
load_dotenv()

# Add project root to Python path
import os.path
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)

# Import from OpenAI agents package
from agents import Agent as OpenAIAgent
from agentkernel.cli import CLI
from agentkernel.openai import OpenAIModule

# Import from local rca_agents module
from rca_agents.tools import code_analyzer

# Create RCA Agent
rca_agent = OpenAIAgent(
    name="RCA_Agent",
    handoff_description="Root Cause Analysis agent for debugging code errors",
    instructions="""You are an RCA expert. When given an error prompt with details, you will:
       1.Use code_analyzer tool to analyze the error and codebase for root cause analysis.This typically helps to understand any code base issue related to the error.
          -This tool use opencode to deeply analyze the codebase, trace function calls, find related files, and identify the root cause of errors if it available in codebase. It provides detailed explanations and actionable solutions.
          -It is acivated as a interactive mode and it can  send prompt again and again to get a good analysis and solution as suitable as possible.
       2.Extract the outcomes of the analysis and provide a clear, concise explanation of the root cause and actionable solutions to fix the error.
          -Clearly seperate the issue + code snippet (if applicable) and the solution in your response.
          -The final response to user should be clear and sharp to understand what and where the error is and relation to the code base.

""",
    tools=[code_analyzer],
)

# Register agent
try:
    OpenAIModule([rca_agent])
except Exception as e:
    # Agent might already be registered
    if "already registered" not in str(e):
        raise

# Run CLI
if __name__ == "__main__":
    CLI.main()