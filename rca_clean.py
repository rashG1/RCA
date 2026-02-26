# #!/usr/bin/env python3
# """
# RCA Agent - Clean CLI Mode (No Debug Logs)
# """
# import os
# import sys
# import logging

# # Suppress ALL logging before any imports
# logging.basicConfig(level=logging.CRITICAL)
# for logger_name in ['openai', 'httpcore', 'httpx', 'asyncio', 'ak', 'agentkernel']:
#     logging.getLogger(logger_name).setLevel(logging.CRITICAL)
#     logging.getLogger(logger_name).disabled = True

# os.environ['AK_LOG_LEVEL'] = 'CRITICAL'

# from dotenv import load_dotenv
# load_dotenv()

# sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# from agents import Agent as OpenAIAgent
# from agentkernel.cli import CLI
# from agentkernel.openai import OpenAIModule
# from agents.tools import code_analyzer

# # Create RCA Agent
# rca_agent = OpenAIAgent(
#     name="RCA_Clean",
#     handoff_description="Root Cause Analysis for code errors",
#     instructions="""You are an RCA expert. When given an error:
# 1. Use code_analyzer tool
# 2. Provide ONLY:
#    - Root Cause
#    - Affected Files  
#    - Solution Steps

# Keep response under 100 words. Be direct and concise.""",
#     tools=[code_analyzer],
# )

# OpenAIModule([rca_agent])

# if __name__ == "__main__":
#     print("\n RCA Agent - Clean Mode")
#     print("=" * 40)
#     print("Describe your error:\n")
#     CLI.main()
