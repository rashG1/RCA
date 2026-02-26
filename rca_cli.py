# #!/usr/bin/env python3
# """
# RCA Agent - CLI Mode
# Run the RCA Agent in interactive CLI mode
# """
# import os
# import sys
# from dotenv import load_dotenv

# # Add project root to Python path
# project_root = os.path.dirname(os.path.abspath(__file__))
# sys.path.insert(0, project_root)

# # Load environment variables
# load_dotenv()

# from agents import Agent as OpenAIAgent
# from agentkernel.cli import CLI
# from agentkernel.openai import OpenAIModule
# from agents.tools import code_analyzer


# # Define RCA Agent
# rca_agent = OpenAIAgent(
#     name="RCA_Agent",
#     handoff_description="Expert agent for Root Cause Analysis of code errors, test failures, and bugs",
#     instructions="""
# You are an expert Root Cause Analysis (RCA) agent specialized in debugging code errors,
# test failures, and understanding complex codebases.

# ## Your Expertise:
# - Analyzing test failures and error messages
# - Tracing function calls across multiple files
# - Understanding code relationships and dependencies
# - Identifying validation errors, missing implementations, and logic bugs

# ## How You Work:
# 1. When given an error, use the code_analyzer tool immediately
# 2. Analyze the results and provide:
#    - **Root Cause**: What exactly is broken and why
#    - **Affected Files**: Which files are involved
#    - **Solution**: Specific steps to fix the issue

# ## Response Format:
# **Root Cause:**
# [Brief explanation of what's broken]

# **Affected Files:**
# - [File1.js] - [What's wrong here]

# **Solution:**
# 1. [Specific fix step 1]
# 2. [Specific fix step 2]

# **Why This Happened:**
# [Brief technical explanation]

# ## Important Rules:
# - ALWAYS use code_analyzer tool for error analysis
# - Be specific - cite file names and line numbers
# - Provide code snippets for fixes when possible
# - Keep responses clear and actionable
# """,
#     tools=[code_analyzer],
# )

# # Register with OpenAI Module
# OpenAIModule([rca_agent])

# if __name__ == "__main__":
#     print(" Starting RCA Agent (CLI Mode)...")
#     print(" Agent: RCA_Agent")
#     print(" Tool: code_analyzer (OpenCode)")
#     print("\nReady to analyze errors! ")
#     print("Type your error description and press Enter.\n")
    
#     CLI.main()
