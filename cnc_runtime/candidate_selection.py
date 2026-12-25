"""Deterministic ranking of validated layouts, never placement by an agent."""
def choose(candidates, settings):
    if not candidates:raise ValueError("Заказ не помещается в доступную область")
    maximum=max(len(c[0]) for c in candidates)
    eligible=[c for c in candidates if len(c[0])==maximum]
    weight=settings.get("balance",100)/100
    def rotations(candidate):
        return sum(abs((i["placement"]["local"][2]+180)%360-180)>1e-6 for i in candidate[0])
    if not settings.get("rotate_for_density",False) and weight==1:
        # If straight placement fulfils the same order on the same area of
        # material, arbitrary rotations must not win by minor bbox differences.
        area=min(c[1]["stock_area_mm2"] for c in eligible)
        material_best=[c for c in eligible if abs(c[1]["stock_area_mm2"]-area)<1e-6]
        fewest=min(rotations(c) for c in material_best)
        eligible=[c for c in material_best if rotations(c)==fewest]
    def normalized(candidate,get):
        values=[get(c) for c in eligible]
        low,high=min(values),max(values)
        return (get(candidate)-low)/(high-low) if high>low else 0
    def score(candidate):
        time=normalized(candidate,lambda c:c[2]["rapid_estimate_s"])
        area=normalized(candidate,lambda c:c[1]["stock_area_mm2"])
        if settings.get("objective","order")=="leftover":
            compact=normalized(candidate,lambda c:-c[1]["useful_remainder_mm2"])
        else:
            compact=normalized(candidate,lambda c:c[2]["envelope_area_mm2"])
        # Area is primary within material optimization; compactness breaks
        # equal-area choices, rather than rewarding spreading across stocks.
        return ((1-weight)*time+weight*area, weight*compact, rotations(candidate))
    return min(eligible,key=score)
