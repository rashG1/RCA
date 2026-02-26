#!/usr/bin/env python
"""
Start RCA Agent Kernel Server
"""
import os
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Set environment
from dotenv import load_dotenv
load_dotenv()

# Import and start
from agents.rca_agent import start_server

if __name__ == "__main__":
    start_server()
