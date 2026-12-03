"""
Multi-step tool-use agent action.
Allows recursive tool calling and planning for complex tasks.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from core import gemini
from core.action_loader import discover_actions, strip_meta

logger = logging.getLogger(__name__)

# Maximum recursion depth to prevent infinite loops
MAX_STEPS = 10


def multi_step_agent(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    """
    Executes a multi-step agent loop to achieve a goal.
    Parameters:
        goal (str): The high-level task to perform.
    """
    goal = parameters.get("goal", "").strip()
    if not goal:
        return "Sir, please provide a goal for the agent."

    # Load available tools
    from pathlib import Path
    actions_dir = Path(__file__).resolve().parent.parent / "actions"
    registry = discover_actions(actions_dir)
    tool_decls = registry.get_tool_declarations()

    # System prompt for planning/reasoning
    system_prompt = (
        "You are an autonomous agent capable of multi-step tool use. "
        "Your goal is: {goal}\n"
        "Break this into steps. Use tools to execute them. "
        "If a tool result is insufficient, refine your plan and call another tool. "
        "When finished, summarize the result."
    ).format(goal=goal)

    messages = [{"role": "user", "content": f"Execute the goal: {goal}"}]
    
    for step in range(MAX_STEPS):
        if player:
            player.write_log(f"Agent (Step {step+1}): Reasoning...")

        # Ask for completion (using the project's LLM engine via gemini ladder/provider)
        try:
            # We use gemini.text/as_json helpers but here we need tool-use capabilities.
            # We rely on the core LLM client (gemini.py) which handles provider switching.
            content, tool_calls = gemini.call_with_tools(
                system_prompt, messages, tool_decls
            )
        except Exception as e:
            msg = f"Agent failed at step {step+1}: {e}"
            if player:
                player.write_log(f"ERR: {msg}")
            return msg

        if tool_calls:
            # Append model's tool calls to history
            messages.append({"role": "model", "tool_calls": tool_calls})
            
            # Execute tools
            for tc in tool_calls:
                name = tc["name"]
                args = tc["args"]
                if player:
                    player.write_log(f"Agent: Calling {name}({args})")
                
                result = registry.run(name, args)
                
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result
                })
        else:
            # Final response
            return content

    return "Agent completed maximum steps without reaching a conclusion."


TOOL = {
    "name": "multi_step_agent",
    "description": (
        "Perform a complex, multi-step task by planning and calling multiple tools in sequence. "
        "Use this for tasks that require reasoning and chained operations."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "goal": {"type": "STRING", "description": "The objective to achieve."}
        },
        "required": ["goal"]
    },
    "handler": multi_step_agent,
}
