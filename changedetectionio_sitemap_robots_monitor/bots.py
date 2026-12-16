"""Who reads a site, and what blocking each one in robots.txt does, in the words of who runs it.

This goes out of date. Each has the page it was read from, CHECKED is when that was.
"""
CHECKED = '2026-12-16'

# (name in the report, token in robots.txt, what it is for, what it means when it is blocked)
SEARCH = [
    ('Google Search', 'Googlebot', "Google can't read your pages"),
    ('Bing', 'Bingbot', "Bing can't read your pages"),
]
AI = [
    # https://developers.openai.com/api/docs/bots
    ('ChatGPT search', 'OAI-SearchBot', "your site will not be shown in ChatGPT search answers"),
    ('ChatGPT training', 'GPTBot', "your pages should not be used for training, ChatGPT search is not affected"),
    # https://support.claude.com/en/articles/8896518
    ('Claude search', 'Claude-SearchBot', "your site can be less visible in Claude's search results"),
    ('Claude training', 'ClaudeBot', "your future pages should not be used for training, Claude's search is not affected"),
    # https://docs.perplexity.ai/guides/bots
    ('Perplexity search', 'PerplexityBot', "your site can be missing from Perplexity's answers"),
    # https://developers.google.com/search/docs/crawling-indexing/google-common-crawlers
    ('Gemini training', 'Google-Extended', "a switch for Google's AI, Google Search reads you as Googlebot"),
    # https://commoncrawl.org/ccbot
    ('Common Crawl', 'CCBot', "your pages are not in a collection that many AI models are trained with"),
]
# Fetches for a person who asked for it, these mostly don't look at robots.txt, so no line in the report promises otherwise:
# ChatGPT-User, Perplexity-User
