"""Use the bundled Crossref adapter with normal HTTPS for its public API."""
from searx.engines import crossref

about = crossref.about
categories = crossref.categories
paging = crossref.paging


def request(query, params):
    result = crossref.request(query, params)
    params['impersonate'] = 'none'
    return result


response = crossref.response
