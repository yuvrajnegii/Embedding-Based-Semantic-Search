import { useState } from "react";
import { motion } from "framer-motion";
import SearchBar from "./components/SearchBar";
import ResultCard from "./components/ResultCard";
import AnswerCard from "./components/AnswerCard";
import LoadingSkeleton from "./components/LoadingSkeleton";
import HomePage from "./components/HomePage";
import AddTopic from "./components/AddTopic";
import TopicList from "./components/TopicList";
import { useToast } from "./context/ToastContext";
import { searchDocuments, streamAsk } from "./api";

export default function App() {
  const { toast } = useToast();
  const [view, setView] = useState("home");
  const [mode, setMode] = useState("search");
  const [results, setResults] = useState([]);
  const [answer, setAnswer] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);
  const [meta, setMeta] = useState(null);
  const [topicsRefreshKey, setTopicsRefreshKey] = useState(0);
  const [prefillQuery, setPrefillQuery] = useState("");
  const [topK, setTopK] = useState(5);
  const [lastQuery, setLastQuery] = useState("");

  function handleReset() {
    setResults([]);
    setAnswer(null);
    setError(null);
    setMeta(null);
    setLastQuery("");
  }

  // Changing the result count re-runs the last query (search mode only; Ask re-runs on submit).
  function handleTopKChange(n) {
    setTopK(n);
    if (lastQuery.trim() && mode === "search") {
      handleSearch({ query: lastQuery, topK: n });
    }
  }

  async function handleSearch({ query, topK: k = topK }) {
    setIsLoading(true);
    setError(null);
    setAnswer(null);

    try {
      if (mode === "ask") {
        setAnswer({ text: "", model: "openai/gpt-oss-20b", sourcesUsed: [], cached: false, refused: false });
        const startTime = performance.now();

        await streamAsk(
          { query, topK: k },
          {
            onMetadata: (meta) => {
              setResults(meta.retrieved_chunks);
              setAnswer((prev) => ({
                ...prev,
                sourcesUsed: meta.sources_used,
                cached: Boolean(meta.cached),
                refused: Boolean(meta.refused),
              }));
              setMeta({
                count: meta.retrieved_chunks.length,
                tookMs: 0,
                query,
                rewritten: meta.rewritten_query || null,
              });
            },
            onToken: (text) => {
              setAnswer((prev) => ({ ...prev, text: prev.text + text }));
            },
            onDone: () => {
              const tookMs = Math.round(performance.now() - startTime);
              setMeta((prev) => (prev ? { ...prev, tookMs } : prev));
            },
            onError: (message) => {
              setError(message);
              toast(message, "error");
            },
          },
        );
        setLastQuery(query);
      } else {
        const data = await searchDocuments({ query, topK: k });
        setResults(data.results);
        setMeta({ count: data.count, tookMs: data.took_ms, query: data.query });
        setLastQuery(query);
      }
    } catch (err) {
      setError(err.message);
      setResults([]);
      setAnswer(null);
      setMeta(null);
      toast(err.message, "error");
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <div className="min-h-screen max-w-5xl mx-auto px-4 py-8 sm:px-6 lg:px-8">
      {view === "home" ? (
        <HomePage onGetStarted={() => setView("app")} />
      ) : (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease: "easeOut" }}
        >
          <header className="flex items-center justify-between mb-2">
            <h1 className="text-2xl font-semibold text-slate-900 dark:text-white">
              Semantic Search
            </h1>
            <button
              onClick={() => setView("home")}
              className="btn-ghost text-sm"
              aria-label="Back to home"
            >
              ← Home
            </button>
          </header>
          <p className="text-sm text-slate-500 dark:text-slate-400 mb-6">
            Search your documents by meaning, not just keywords.
          </p>

          {/* Input Zone */}
          <div className="space-y-4 mb-6">
            <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 p-3 bg-slate-50 dark:bg-gray-800/50 rounded-lg border border-slate-200 dark:border-gray-700">
              <div className="flex gap-1 bg-white dark:bg-gray-800 rounded-md p-1 border border-slate-200 dark:border-gray-700">
                <button
                  onClick={() => setMode("search")}
                  className={`text-sm px-3 py-1.5 rounded-md transition-all duration-150 ${
                    mode === "search"
                      ? "bg-white text-black"
                      : "text-slate-400 hover:text-white hover:bg-white/5"
                  }`}
                >
                  Search
                </button>
                <button
                  onClick={() => setMode("ask")}
                  className={`text-sm px-3 py-1.5 rounded-md transition-all duration-150 ${
                    mode === "ask"
                      ? "bg-white text-black"
                      : "text-slate-400 hover:text-white hover:bg-white/5"
                  }`}
                >
                  Ask AI
                </button>
              </div>

              <button
                onClick={handleReset}
                title="Clear results"
                className="btn-ghost text-sm whitespace-nowrap"
              >
                ↻ Clear
              </button>
            </div>

            <AddTopic onTopicAdded={() => setTopicsRefreshKey((k) => k + 1)} />

            <TopicList
              refreshKey={topicsRefreshKey}
              onTopicClick={(topic) => setPrefillQuery(topic)}
            />

            <SearchBar
              onSearch={handleSearch}
              isLoading={isLoading}
              prefillQuery={prefillQuery}
              topK={topK}
              onTopKChange={handleTopKChange}
            />
          </div>

          {/* Visual separator between input zone and results zone */}
          <div className="relative mb-6">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-slate-200 dark:border-gray-700" />
            </div>
            <div className="relative flex justify-center text-sm">
              <span className="bg-[var(--bg-primary)] px-4 text-slate-500 dark:text-slate-400">
                Results
              </span>
            </div>
          </div>

          {!meta && !isLoading && !error && results.length === 0 && (
            <div className="text-center text-sm text-slate-500 dark:text-slate-400 py-14 animate-fade-in">
              <svg className="w-12 h-12 mx-auto text-slate-300 dark:text-slate-600 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M5 3v4M3 5h4M6 17v4m-2-2h4m5-16l2.286 6.857L21 12l-5.714 2.143L13 21l-2.286-6.857L5 12l5.714-2.143L13 3z" />
              </svg>
              <p className="font-medium text-slate-600 dark:text-slate-300">
                Your corpus is ready to explore
              </p>
              <p className="text-xs mt-1.5 max-w-sm mx-auto">
                Ask a question above to find matches, or add a document to sharpen the signal.
              </p>
            </div>
          )}

          {meta && (
            <div className="text-xs text-slate-500 dark:text-slate-400 mb-3 flex flex-wrap items-center gap-x-4 gap-y-1">
              <span>
                {mode === "ask"
                  ? `${meta.count} source chunk${meta.count !== 1 ? "s" : ""}`
                  : `${meta.count} result${meta.count !== 1 ? "s" : ""}`}
              </span>
              <span>· {meta.tookMs}ms</span>
              <span>Query: "{meta.query}"</span>
              {meta.rewritten && <span>· searched as: "{meta.rewritten}"</span>}
            </div>
          )}

          {answer && (
            <AnswerCard
              answer={answer.text}
              sourcesUsed={answer.sourcesUsed}
              cached={answer.cached}
              refused={answer.refused}
              isStreaming={isLoading && mode === "ask"}
            />
          )}

          {!isLoading && !error && results.length === 0 && meta && !(mode === "ask" && answer?.refused) && (
            <div className="text-center text-sm text-slate-500 dark:text-slate-400 py-12 animate-fade-in">
              <svg className="w-12 h-12 mx-auto text-slate-300 dark:text-slate-600 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
              {mode === "search" ? (
                <>
                  <p>No matching passages found.</p>
                  <p className="text-xs mt-1">Try different keywords or add a document that covers this.</p>
                </>
              ) : (
                <p className="text-xs">No source passages were used for this question.</p>
              )}
            </div>
          )}

          {isLoading && mode === "search" && <LoadingSkeleton count={3} />}

          <div className="space-y-3">
            {!(isLoading && mode === "search") &&
              results.map((result, i) => (
                <ResultCard
                  key={result.chunk_id}
                  result={result}
                  isTopResult={i === 0}
                  index={i}
                  query={meta?.query || lastQuery}
                />
              ))}
          </div>
        </motion.div>
      )}
    </div>
  );
}
