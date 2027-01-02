"""Repères posés sur une carte (boutiques, cabinets)."""


def parse_coord(value, limit):
    """Texte envoyé par le formulaire → nombre entre -limit et +limit, ou None."""
    try:
        number = float(str(value).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    if number != number or abs(number) > limit:      # NaN ou hors de la Terre
        return None
    return round(number, 6)


def parse_point(data, lat_name='latitude', lng_name='longitude'):
    """(latitude, longitude) si les deux sont valides, sinon (None, None)."""
    lat, lng = parse_coord(data.get(lat_name), 90), parse_coord(data.get(lng_name), 180)
    if lat is None or lng is None:
        return None, None
    return lat, lng
