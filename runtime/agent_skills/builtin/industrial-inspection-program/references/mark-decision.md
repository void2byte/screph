# Marking verification program

Screph currently has no registered DataMatrix decoder.
Do not generate a call to an invented `decode_mark` and do not install a library through
the skill. When there is no permitted decoder, report this as a blocker; the decision
logic can still be checked separately on explicitly given observations.

## Observation and decision contract

Freeze the case/source/ROI hash, the required symbology and the exact expected payload
from the user specification. Save raw bytes, encoding/ECI, geometry and transform of
each symbol, decoder version/settings, duration, termination reason and the
preprocessing policy. Convert bytes to text according to an explicit protocol; do not
remove leading zeros, NUL or service separators.
A symbol that decodes is not yet the required identifier: check the two separately.

Check the rows from top to bottom; the first match gives the decision. The last six rows
apply only to a search that is confirmed complete.

| Observation in the given ROI | Decision |
| --- | --- |
| Absence of a mark is confirmed, but a symbol was found | `inconsistent_evidence` |
| Decoder error | `decoder_error` |
| Search stopped by a time limit | `unobserved_timeout`, even if the partial list already contains the expected code |
| Completeness of the search is not confirmed, for example after a symbol count limit | `decoder_unobserved`, even if the partial list already contains the expected code |
| More than one distinct symbol | `ambiguous`; do not merge identical payloads of two symbols |
| One valid symbol with the exact expected bytes | `matched` |
| One valid symbol with other bytes | `wrong_payload` |
| Empty, a separate localizer confirms the presence of a mark | `unreadable` |
| Empty, a separate qualified check confirms the absence of a mark | `no_mark` |
| Empty, presence unknown | `unknown` |

The [original decision example](mark-decision.py.txt) implements this table in
`classify_mark`, without a decoder and equipment actions. The caller sets `presence` to
`present`, `absent` or `unknown`, and `decoding` to `complete`, `timeout`, `error` or
`unknown`. The decoder adapter may set `complete` only with proof that the search of the
agreed ROI was completed; elapsed time and `[]` do not serve as such proof. Running the
example checks the policy, not the quality of CV. Save the result together with the
original observations; it is not a PLC command and not a production PASS.

## Limits of the published scripts that were read

In [pylibdmtx master](https://github.com/NaturalHistoryMuseum/pylibdmtx/blob/master/pylibdmtx/pylibdmtx.py)
`decode` stops searching on a missing region both on completion and on time; the result
list does not convey this difference. `max_count` also limits the search. The wrapper
extracts bytes through `string_at` without a length; for a contract with embedded NUL,
check exact preservation of the payload separately. Do not promise it for this revision.
Read 2026-10-04, the library was not run.

[DPM decoder main](https://github.com/arunkumarmc/DPM-Data-Matrix-Decoder/blob/main/decoder.py)
does a fixed resize/crop, blur, Otsu/closing and returns the first object in UTF-8.
It is a particular preprocessing example. Neither the crop, nor the kernel, nor the
choice of the first symbol is carried over as a universal recipe. For small modules,
closing may destroy the structure: check each variant on held-out cases.

[ZXing-C++ master blackbox runner](https://github.com/zxing-cpp/zxing-cpp/blob/master/test/blackbox/BlackboxTestRunner.cpp)
accumulates missing and unexpected separately; the return count refers to failed
missing. Therefore a successful exit of this runner does not prove the absence of extra
symbols. All three links point to branches that can change: the mechanisms were read, but
no pinned decoder version was qualified. Third-party code is neither copied nor run.

## Acceptance and the full denominator

Cases: exact, wrong-but-valid, empty, present-unreadable, clipped, glare, two symbols,
same payload twice, timeout before/after first result, decoder error, significant
leading zeros/NUL. Each needs independent truth.
Count exact matches, false accepts, wrong payload, ambiguous, unreadable, unknown and
errors over **all assigned** cases. Show coverage and latency separately; excluding hard
frames is not an accuracy improvement. Freeze preprocessing and budget before holdout.
A real metal DPM benchmark is not yet qualified.
