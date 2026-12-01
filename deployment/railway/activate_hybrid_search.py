"""Keep the existing Tavily key and deploy Tavily-first search with local quota fallback."""
import sys
from activate_independent_search import main

if __name__ == '__main__':
    main(['--mode', 'hybrid', *sys.argv[1:]])
