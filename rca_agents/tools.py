"""
RCA Agent Tools - OpenCode Integration
"""
import subprocess
import sys
import os
from pathlib import Path
from typing import Dict
from dotenv import load_dotenv
from agents import function_tool

# Load environment variables
load_dotenv()


@function_tool
def code_analyzer(error_description: str, code_path: str = "./code") -> str:
    """
    Analyzes code errors and provides root cause analysis with solutions.
    
    This tool uses OpenCode AI to deeply analyze your codebase, trace function calls,
    find related files, and identify the root cause of errors. It provides detailed
    explanations and actionable solutions.
    
    Use this when:
    - Any test case failure it need to refer the test code related to that failure.
    - A test is failing and you need to understand its a code base problem by start analyze from the test case failing.
    - You see an error message and need root cause analysis
    - Code is not behaving as expected
    - You need to trace how a function works across files and there connectivity

    using mechanism:
    - This tool is activated in an interactive mode, allowing you to send prompts repeatedly to refine the analysis and solutions as needed. You can ask follow-up questions or request further details based on the initial analysis.
    - Follow the clues and functions and imports after clear research of Failed test case.After ckearing no error in test code base then go through the code base and find the related code and functions and trace them to find the root cause of the error.
    - If not found any error in code bases then follow up the logical and bussiness logic of the code and find the root cause of the error.
    - Do this recursively in a comprehensive way to find the root cause of the error and provide a clear solution for that.
         
    
    :param error_description: Detailed description of the error, including:
        - Error message or exception
        - File path where error occurs
        - Test case name (if applicable)
        - Expected vs actual behavior
    :param code_path: Path to the codebase to analyze (default: "./code/p8-e2e/.....")
    :return: Complete OpenCode analysis output as raw text
    """
    
    # Get absolute path to RCA directory
    rca_dir = Path(__file__).parent.parent
    
    try:
        # Run OpenCode with proper environment - pass error directly as user provided
        env = os.environ.copy()
        result = subprocess.run(
            [sys.executable, "-m", "code_analyzer.main", "--code", code_path, "--error", error_description],
            capture_output=True,
            text=True,
            cwd=str(rca_dir),
            env=env,
            timeout=300
        )
        
        # Return exact OpenCode output
        analysis = result.stdout.strip() if result.returncode == 0 else result.stderr.strip()
        
        return analysis  # Return raw string, not dict
        
    except subprocess.TimeoutExpired:
        return "Analysis took too long (>5 minutes). Try a more specific error."
    except Exception as e:
        return f"Error: {str(e)}"
