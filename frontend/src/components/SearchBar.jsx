import { useState, useEffect, useRef, useCallback } from "react";

const TOP_K_OPTIONS = [3, 5, 10];

export default function SearchBar({ onSearch, isLoading, prefillQuery, topK, onTopKChange }) {
  const [query, setQuery] = useState("");
  const textareaRef = useRef(null);
  const [isFocused, setIsFocused] = useState(false);

  useEffect(() => {
    if (prefillQuery) setQuery(prefillQuery);
  }, [prefillQuery]);

  // Auto-grow the textarea's height to fit its content
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [query]);

  // Keyboard shortcut: / to focus search
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === "/" && e.target.tagName !== "TEXTAREA" && e.target.tagName !== "INPUT") {
        e.preventDefault();
        textareaRef.current?.focus();
      }
      if (e.key === "Escape") {
        textareaRef.current?.blur();
        if (query) setQuery("");
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [query]);

  const handleSubmit = useCallback((e) => {
    e.preventDefault();
    if (!query.trim()) return;
    onSearch({ query, topK });
  }, [query, topK, onSearch]);

  const handleKeyDown = useCallback((e) => {
    // Enter submits, Shift+Enter inserts a newline
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  }, [handleSubmit]);

  return (
    <form onSubmit={handleSubmit} className="mb-4 animate-slide-up">
      <div className="flex gap-2 mb-3 items-end">
        <label htmlFor="search-input" className="sr-only">
          Search query
        </label>
        <textarea
          ref={textareaRef}
          id="search-input"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={handleKeyDown}
          onFocus={() => setIsFocused(true)}
          onBlur={() => setIsFocused(false)}
          placeholder="Search your documents... (press / to focus)"
          rows={1}
          className={`
            flex-1 bg-white dark:bg-gray-800 border rounded-lg px-4 py-3 text-sm text-slate-900 dark:text-white placeholder-slate-400 dark:placeholder-slate-500
            resize-none overflow-hidden leading-relaxed max-h-40 overflow-y-auto transition-all duration-150
            focus-visible-ring
            ${isFocused
              ? "border-white"
              : "border-slate-200 dark:border-gray-700 hover:border-slate-300 dark:hover:border-gray-600"
            }
            ${isLoading ? "bg-slate-50 dark:bg-gray-800/50" : ""}
          `}
          aria-describedby="topk-help"
        />
        <button
          type="submit"
          disabled={isLoading || !query.trim()}
          className={`
            btn-primary px-4 py-3 min-w-[100px] whitespace-nowrap
            ${isLoading || !query.trim() ? "opacity-50 cursor-not-allowed" : ""}
            active:scale-95
          `}
          aria-label={isLoading ? "Searching..." : "Search"}
        >
          {isLoading ? (
            <span className="flex items-center gap-2">
              <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24" aria-hidden="true">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" fill="none" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              Searching...
            </span>
          ) : (
            "Search"
          )}
        </button>
      </div>

      <div className="flex items-center gap-3" id="topk-help">
        <span className="text-xs text-slate-500 dark:text-slate-400">Results</span>
        <div
          className="flex gap-1 bg-white dark:bg-gray-800 rounded-md p-1 border border-slate-200 dark:border-gray-700"
          role="group"
          aria-label="Number of results"
        >
          {TOP_K_OPTIONS.map((n) => (
            <button
              key={n}
              type="button"
              onClick={() => onTopKChange?.(n)}
              aria-pressed={topK === n}
              className={`text-xs font-mono px-3 py-1 rounded-md transition-all duration-150 ${
                topK === n
                  ? "bg-white text-black"
                  : "text-slate-400 hover:text-white hover:bg-white/5"
              }`}
            >
              {n}
            </button>
          ))}
        </div>
      </div>

    </form>
  );
}
