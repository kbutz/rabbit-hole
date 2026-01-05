import requests
import os
import logging
from google import genai
import json
import time
from datetime import datetime

try:
    from config import GEMINI_API_KEY
except ImportError:
    GEMINI_API_KEY = None
    logging.warning("Could not import config. GEMINI_API_KEY not found.")

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configure Gemini
client = None
if GEMINI_API_KEY:
    client = genai.Client(api_key=GEMINI_API_KEY)
else:
    logger.warning("GEMINI_API_KEY is missing. AI features will be disabled.")

USER_AGENT = "RabbitHoleBookExplorer/1.0 (kyle.butz@example.com)" # Replace with valid contact if possible

def search_book_open_library(query):
    """
    Search for a book on Open Library and return metadata.
    """
    try:
        url = "https://openlibrary.org/search.json"
        params = {"q": query, "limit": 1}
        headers = {"User-Agent": USER_AGENT}
        response = requests.get(url, params=params, headers=headers)
        response.raise_for_status()
        data = response.json()

        if data.get("numFound", 0) > 0:
            doc = data["docs"][0]
            return {
                "title": doc.get("title"),
                "author_name": doc.get("author_name", ["Unknown"])[0],
                "key": doc.get("key"), # Work ID like /works/OL123W
                "isbn": doc.get("isbn", [])
            }
        return None
    except Exception as e:
        logger.error(f"Error searching Open Library: {e}")
        return None

def fetch_wikidata_influences(author_name):
    """
    Query Wikidata for authors influenced by or influencing the given author.
    Returns a list of books (notable works) from related authors.
    """
    url = "https://query.wikidata.org/sparql"

    # This SPARQL query finds authors who influenced or were influenced by the given author
    # and selects one notable work for them.
    sparql_query = f"""
    SELECT ?relatedAuthorLabel ?bookLabel ?relationType WHERE {{
      # Find the author item by name
      ?author rdfs:label "{author_name}"@en.

      {{
        # Influenced BY
        ?relatedAuthor wdt:P737 ?author.
        BIND("influenced_by" AS ?relationType)
      }}
      UNION
      {{
        # Influenced
        ?author wdt:P737 ?relatedAuthor.
        BIND("influenced" AS ?relationType)
      }}

      # Get a notable work or just a work
      ?relatedAuthor wdt:P800 ?book.

      # Labels
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en". }}
    }}
    LIMIT 10
    """

    try:
        headers = {"User-Agent": USER_AGENT}
        response = requests.get(url, params={'format': 'json', 'query': sparql_query}, headers=headers)
        response.raise_for_status()
        data = response.json()

        results = []
        seen_books = set()

        for item in data['results']['bindings']:
            book_title = item.get('bookLabel', {}).get('value')
            author = item.get('relatedAuthorLabel', {}).get('value')
            relation = item.get('relationType', {}).get('value')

            if book_title and book_title not in seen_books:
                seen_books.add(book_title)
                results.append({
                    "title": book_title,
                    "author": author,
                    "type": "influence",
                    "relation_detail": relation
                })
        return results
    except Exception as e:
        logger.error(f"Error querying Wikidata: {e}")
        return []

def fetch_ai_recommendations(book_title, author_name):
    """
    Use Gemini to get recommendations with context.
    """
    if not client:
        logger.warning("No Google API Key found. Skipping AI recommendations.")
        return []

    try:
        model_name = 'gemini-2.0-flash'
        prompt = f"""Based on discussions from Reddit, Goodreads, and literary forums, 
what are 3 books consistently recommended to readers who enjoyed '{book_title}' by {author_name}? 
For each book, provide a short 'reason' (1 sentence) explaining WHY it is recommended (e.g., similar prose, themes, or vibe). 
Return ONLY a JSON array of objects with keys 'title', 'author', and 'reason'. 
Example: [{{"title": "The Light Fantastic", "author": "Terry Pratchett", "reason": "It continues the comedic fantasy style with the same witty tone."}}]"""

        response = client.models.generate_content(
            model=model_name,
            contents=[prompt]
        )
        text = response.text

        # Clean up code blocks if present
        if text.startswith("```json"):
            text = text[7:]
        if text.endswith("```"):
            text = text[:-3]

        recommendations = json.loads(text.strip())

        results = []
        for rec in recommendations:
            results.append({
                "title": rec.get("title"),
                "author": rec.get("author"),
                "reason": rec.get("reason", "Recommended by AI"),
                "type": "recommendation"
            })
        return results
    except Exception as e:
        logger.error(f"Error fetching AI recommendations: {e}")
        return []

def fetch_ai_citations(book_title, author_name):
    """
    Use Gemini to find books mentioned within the text (citations/allusions).
    """
    if not client:
        return []

    try:
        model_name = 'gemini-2.0-flash'
        prompt = f"""Analyze the text of '{book_title}' by {author_name}.
Identify real-world books, poems, or plays that are explicitly mentioned, read by characters, or significantly alluded to within the narrative.
Do NOT include books that just influenced the author but are not in the text.
For each found work, provide a brief 'context' explaining where or how it appears (e.g., "Read by Character X in Chapter 5").
Return ONLY a JSON array of objects with keys 'title', 'author', and 'context'.
Example: [{{"title": "The Mysteries of Udolpho", "author": "Ann Radcliffe", "context": "Read by Catherine Morland who expects similar gothic events."}}]"""

        response = client.models.generate_content(
            model=model_name,
            contents=[prompt]
        )
        text = response.text

        # Clean up code blocks if present
        if text.startswith("```json"):
            text = text[7:]
        if text.endswith("```"):
            text = text[:-3]

        citations = json.loads(text.strip())

        results = []
        for cit in citations:
            results.append({
                "title": cit.get("title"),
                "author": cit.get("author"),
                "context": cit.get("context", "Mentioned in text"),
                "type": "citation"
            })
        return results
    except Exception as e:
        logger.error(f"Error fetching AI citations: {e}")
        return []

def save_research_to_history(data):
    """Saves the research data to the history directory."""
    try:
        safe_title = "".join([c for c in data['source_book']['title'] if c.isalnum() or c in (' ', '-', '_')]).strip().replace(' ', '_')
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"history/{safe_title}_{timestamp}.json"
        
        with open(filename, 'w') as f:
            json.dump(data, f, indent=2)
        logger.info(f"Saved research to {filename}")
    except Exception as e:
        logger.error(f"Failed to save history: {e}")

def get_related_books_data(query):
    """
    Main entry point to get related books.
    """
    # 1. Search for the book
    core_book = search_book_open_library(query)

    if not core_book:
        return {"error": "Book not found"}

    results = []

    # Add the core book itself as the source
    results.append({
        "title": core_book['title'],
        "author": core_book['author_name'],
        "type": "source"
    })

    # 2. Parallel Fetching (Sequential here for simplicity, but could be async)

    # Influences (Wikidata)
    influences = fetch_wikidata_influences(core_book['author_name'])
    results.extend(influences)

    # Citations (AI - Books mentioned in text)
    citations = fetch_ai_citations(core_book['title'], core_book['author_name'])
    results.extend(citations)

    # Recommendations (AI - Similar books)
    recommendations = fetch_ai_recommendations(core_book['title'], core_book['author_name'])
    results.extend(recommendations)

    data = {
        "source_book": core_book,
        "related": results
    }
    
    # Save history
    save_research_to_history(data)

    return data