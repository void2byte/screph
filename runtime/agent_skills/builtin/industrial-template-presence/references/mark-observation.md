# Presence of a mark and reading its content

Apply when the user checks a label, a marking or a known
fragment of a part. A template match shows only similarity in the ROI. It does not
confirm the payload, the uniqueness of a serial number or that a decoder can read
a direct part mark (DPM). Screph currently has no registered DataMatrix decoder.

1. Treat three tasks separately: locating the mark, decoding it and comparing the
   payload with the exact expected identifier. Freeze the ROI and source revision.
2. With template matching, save `best_score`, the best and second-best matches, how their
   positions agree with the expected layout, and the results for a missing and a similar
   mark. `template_matches` lists only matches that reach the threshold; to see a weaker
   second match, make a separate diagnostic run with a lower threshold.
   One match of a texture that resembles a finder pattern does not prove that a valid
   symbol is present.
3. If the decoder search is confirmed complete and found nothing, the result is
   `unreadable` when the marking is confirmed visible and `unknown` when its presence is
   unknown. `no_mark` requires independent evidence of absence in the given ROI and
   suitable frame quality.
4. Several symbols mean ambiguity, even with identical bytes. One valid code with another
   payload is a mismatch (`wrong_payload`), not a CV error. In the handoff to Code, pass
   all symbols found, their original bytes and a self-contained decision specification.
5. If there is no decoder, do not imitate it with OCR. OCR applies to the human-readable
   text of a label and is checked separately from the machine-readable code.

[pylibdmtx decode](https://github.com/NaturalHistoryMuseum/pylibdmtx/blob/master/pylibdmtx/pylibdmtx.py)
was read directly on 2026-10-04: an empty/partial list does not distinguish between end of search,
timeout and the limit on the number of symbols. Record the termination reason, or
`unknown` if it is not available; do not assume `no_mark`. Screph does not include this
library, and it was not checked on metal parts. The decision table and example are in the
`industrial-inspection-program` skill, which is available to the Code agent. The example
is checked separately from CV.

Negative cases to check: a missing label, glare, a mark at the ROI edge, an unreadable
code, two codes and a valid code with another payload. No automatic command to equipment
follows from a presence or decoding result; the owner's current policy applies.
