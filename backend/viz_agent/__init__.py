"""Visualization agent: proposes chart specs for a finished result table.

`visualize_result` attaches chart presentations to a FinalResult; `create_visualization_agent` builds the model-backed
chooser. The model sees column names and a value-free profile only, never data rows (see profile.py).
"""

from .agent import create_visualization_agent, visualize_result

__all__ = ["create_visualization_agent", "visualize_result"]
