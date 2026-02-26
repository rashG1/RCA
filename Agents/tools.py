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
def code_analyzer(error_description: str, code_path: str = "./code/p8-e2e") -> Dict[str, str]:
    """
    Analyzes code errors and provides root cause analysis with solutions.
    
    This tool uses OpenCode AI to deeply analyze your codebase, trace function calls,
    find related files, and identify the root cause of errors. It provides detailed
    explanations and actionable solutions.
    
    Use this when:
    - A test is failing and you need to understand why
    - You see an error message and need root cause analysis
    - Code is not behaving as expected
    - You need to trace how a function works across files
    
    :param error_description: Detailed description of the error, including:
        - Error message or exception
        - File path where error occurs
        - Test case name (if applicable)
        - Expected vs actual behavior
    :param code_path: Path to the codebase to analyze (default: "./code/p8-e2e")
    :return: JSON object with root_cause, affected_files, solution, and full_analysis
    """
    
    # Get absolute path to RCA directory
    rca_dir = Path(__file__).parent.parent
    
    try:
        analysis_prompt = (
            "Read-only analysis only. Do not modify files or suggest edits. "
            "Return only reason and solution.\n"
            f"{error_description}"
        )
        # Run OpenCode RCA analysis (interactive mode runs /init automatically)
        # Pass environment with OpenAI API key
        env = os.environ.copy()
        
        result = subprocess.run(
            [
                sys.executable, "-m", "src.main",
                "--code", code_path,
                "--interactive",
            ],
            input=f"{analysis_prompt}\nexit\n",
            capture_output=True,
            text=True,
            cwd=str(rca_dir),
            env=env,
            timeout=600
        )
        
        if result.returncode != 0:
            return {
                "status": "error",
                "message": f"Analysis failed: {result.stderr}",
                "root_cause": "Unable to analyze",
                "solution": "Check if OpenCode is properly configured"
            }
        
        # Parse OpenCode output
        analysis = result.stdout
        
        # Extract key information from analysis
        return {
            "status": "success",
            "root_cause": _extract_root_cause(analysis),
            "affected_files": _extract_files(analysis),
            "solution": _extract_solution(analysis),
            "full_analysis": analysis
        }
        
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "message": "Analysis took too long (>2 minutes)",
            "root_cause": "Analysis timeout",
            "solution": "Try with a more specific error description"
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
            "root_cause": "Tool execution failed",
            "solution": f"Check RCA tool configuration: {str(e)}"
        }


def _extract_root_cause(analysis: str) -> str:
    """Extract root cause summary from analysis"""
    # Look for common root cause indicators
    lines = analysis.split('\n')
    for i, line in enumerate(lines):
        lower = line.lower()
        if any(keyword in lower for keyword in ['root cause', 'reason:', 'issue:', 'problem:']):
            # Return this line and next 2-3 lines
            return ' '.join(lines[i:i+3])
    
    # If no specific root cause found, return first meaningful paragraph
    meaningful_lines = [l for l in lines if len(l.strip()) > 50]
    return meaningful_lines[0] if meaningful_lines else "See full analysis"


def _extract_files(analysis: str) -> str:
    """Extract affected file paths from analysis"""
    import re
    # Find file paths in analysis
    file_pattern = r'[a-zA-Z0-9_\-/]+\.(js|ts|py|java|jsx|tsx|spec\.js)'
    files = re.findall(file_pattern, analysis)
    unique_files = list(set(files))[:5]  # Top 5 unique files
    return ', '.join(unique_files) if unique_files else "Multiple files"


def _extract_solution(analysis: str) -> str:
    """Extract solution/fix from analysis"""
    lines = analysis.split('\n')
    for i, line in enumerate(lines):
        lower = line.lower()
        if any(keyword in lower for keyword in ['solution:', 'fix:', 'to resolve', 'you should', 'need to']):
            # Return this line and next 2-3 lines
            return ' '.join(lines[i:i+3])
    
    # Look for code suggestions
    code_blocks = [l for l in lines if '```' in l or 'function' in l or 'const' in l]
    if code_blocks:
        return f"Code fix suggested: {code_blocks[0][:100]}..."
    
    return "See full analysis for solution details"
