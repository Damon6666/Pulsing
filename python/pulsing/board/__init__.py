"""A team board: named tasks with leases, and an append-only record of who did what."""

from .board import Board, BoardClient, board_name

__all__ = ["Board", "BoardClient", "board_name"]
