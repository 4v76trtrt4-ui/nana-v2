import re


class SimpleParser:
    def parse_route_text(self, text):
        if not text:
            return None

        text = text.replace("\n", " ")
        text = re.sub(r"\s+", " ", text).strip()

        # /route Destin FL Paris VA
        match = re.search(
            r"/route\s+([A-Za-z .'-]+?)\s+([A-Z]{2})\s+([A-Za-z .'-]+?)\s+([A-Z]{2})",
            text,
            re.IGNORECASE,
        )
        if match:
            return self._result(match)

        # Pickup today Destin, FL Delivery Paris, VA
        match = re.search(
            r"Pickup(?:\s+today)?\s+([A-Za-z .'-]+?),?\s+([A-Z]{2}).*?"
            r"Delivery\s+([A-Za-z .'-]+?),?\s+([A-Z]{2})",
            text,
            re.IGNORECASE,
        )
        if match:
            return self._result(match)

        # From Destin, FL to Paris, VA
        match = re.search(
            r"From\s+([A-Za-z .'-]+?),?\s+([A-Z]{2}).*?"
            r"(?:to|Delivery)\s+([A-Za-z .'-]+?),?\s+([A-Z]{2})",
            text,
            re.IGNORECASE,
        )
        if match:
            return self._result(match)

        return None

    def _result(self, match):
        return {
            "pickup_city": match.group(1).strip(),
            "pickup_state": match.group(2).upper(),
            "delivery_city": match.group(3).strip(),
            "delivery_state": match.group(4).upper(),
        }