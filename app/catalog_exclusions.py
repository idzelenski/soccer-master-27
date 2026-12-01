"""Explicit exclusions for stale historical squad rows in otherwise current club sources.

The OpenFootballBase 2026/27 Levante source page revision 176236998 contains 14
former players alongside the current squad. Preserve their source catalogue rows
for audit, but never include them in playable career rosters.
"""

HISTORICAL_ROSTER_EXCLUSIONS: dict[str, frozenset[str]] = {
    "Q8823": frozenset({
        "name:20a1c5feb5aa9a4e93b6",  # Agustín Dolz
        "name:677226a2e8345dc2a2c3",  # Arouna Koné
        "name:59b0fa1cca95a873afc8",  # David Barral
        "Q351473",                    # Felipe Caicedo
        "name:cd040aa0174bd16f2341",  # Félix Ettien
        "name:a07fa4e5747e2105b168",  # Iñaki Descarga
        "name:86cd9b0d08e97e9468b6",  # José Barkero
        "name:7474e1b65a2ebb10e5c5",  # Juanfran
        "name:e675c02869e1ecff4392",  # Riga Mustapha
        "Q7358599",                    # Roger Martí (listed as Roger)
        "name:49c83ce8b9c6ddd4eb97",  # Sergio Ballesteros
        "Q16232362",                   # Sergio Postigo
        "Q2531122",                    # Vicente Iborra
        "name:974b50e71a1251377260",  # Vicente Latorre
    }),
}


def is_historical_roster_excluded(club_source_id: str | None, player_source_id: str | None) -> bool:
    """Return whether a player is a known stale record for a particular club source."""
    if not club_source_id or not player_source_id:
        return False
    return player_source_id in HISTORICAL_ROSTER_EXCLUSIONS.get(club_source_id, frozenset())


# Verified duplicate: synthetic Moreirense Rodri row carries Barcelona Rodri's profile attributes.
INVALID_DUPLICATE_WORLD_PLAYER_SOURCE_IDS: frozenset[str] = frozenset({"Q113826249"})
