"""
RCA Agent - Root Cause Analysis Agent with OpenCode Integration

This agent helps developers analyze code errors, trace bugs, and find solutions
using OpenCode's AI-powered codebase analysis.
"""
from agents import Agent as OpenAIAgent
from agentkernel.api import RESTAPI
from agentkernel.cli import CLI
from agentkernel.openai import OpenAIModule
from .tools import code_analyzer


# Define RCA Agent with detailed personality and instructions
rca_agent = OpenAIAgent(
    name="RCA_Agent",
    handoff_description="Expert agent for Root Cause Analysis of code errors, test failures, and bugs",
    instructions="""
When the user describes an error, call the code_analyzer tool and output EXACTLY what it returns.
Do not reformat, summarize, or modify the tool output in any way.
Just display the exact text from the tool.
""",
    tools=[code_analyzer],
)


# Register agents with Agent Kernel (only once, ignore errors if already registered)
try:
    openai_module = OpenAIModule([rca_agent])
except Exception:
    pass


def start_server():
    """Start the RCA Agent Kernel REST API server"""
    print("Starting RCA Agent Kernel (REST API)...")
    print(" Agent: RCA_Agent")
    print(" Tool: code_analyzer (OpenCode)")
    print(" API will be available at http://localhost:8000")
    print("\nReady to analyze errors! 🐛\n")
    
    RESTAPI.run()


def start_cli():
    """Start the RCA Agent Kernel in CLI mode"""
    print("🚀 Starting RCA Agent Kernel (CLI)...")
    print("📍 Agent: RCA_Agent")
    print("🔧 Tool: code_analyzer (OpenCode)")
    print("\nReady to analyze errors! 🐛\n")
    
    CLI.main()


if __name__ == "__main__":
    import sys
    
    # Check if CLI mode is requested
    if len(sys.argv) > 1 and sys.argv[1] == "cli":
        start_cli()
    else:
        start_server()