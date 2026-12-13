"""Music direction for the AI workflow's listening-purpose choices."""

PURPOSES = {
    "General listening": "balanced dynamics, clear hooks, and room for contrast",
    "Study": "low-distraction instrumental focus, restrained dynamics, a repeating motif with subtle variations",
    "Work / Focus": "steady forward motion, moderate energy, subtle harmonic development, no loud entrances",
    "Walking": "easy 95–115 BPM walking pulse, light percussion, a steady stride and gradual variation",
    "Sleeping": "slow spacious texture, very soft transitions, no drums, no sudden changes, sustained harmonies",
    "Running": "steady 155–175 BPM or half-time equivalent, clear accents, no beatless breakdowns",
    "Workout": "steady 125–145 BPM groove, pronounced drums and bass, sustained energy between sections",
    "Relaxation": "warm soft dynamics, slow chord changes, gentle melodic development",
    "Meditation": "unhurried breathing space, quiet sustained textures and sparse motif variation",
    "Reading": "soft accompaniment, no foreground solos, even volume and gentle transitions",
    "Gaming": "clear pulse, evolving patterns and contrasting textures with controlled peaks",
}
ETHIOPIAN_BRIEF = (
    "original Ethiopian-inspired Ethio-jazz instrumental, minor tizita-inspired melodic contour, "
    "warm electric piano, melodic bass and hand percussion, lilting 6/8 where it fits the activity"
)


def direct_movement(movement, purpose):
    if purpose in {"Sleeping", "Meditation", "Reading", "Relaxation"}:
        return ("develop a short motif through voicing and texture, with small changes at phrase boundaries; "
                "preserve the quiet dynamics and follow the activity brief")
    if purpose in {"Running", "Workout", "Walking"}:
        return ("introduce a motif, then change bass, accents and countermelody in contrasting phrases; "
                "keep the pulse and tempo steady, including the ending")
    if purpose in {"Study", "Work / Focus"}:
        return ("introduce a recurring motif, then reharmonize it and vary one layer at a time; "
                "keep the background pulse and dynamics consistent")
    return movement
