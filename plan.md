# A.U.R.A. Master Build Plan
**A**utonomous **U**pdating & **R**ecursive **A**gent

## 1. System Architecture & Philosophy
A.U.R.A. is designed to solve the "amnesia" and "infinite loop" problems of standard LLM agents. She operates on a continuous cycle of execution, reflection, and memory consolidation.

### Core Mechanics
* **The Brain (Reasoning):** Uses a ReAct (Reason + Act) prompting loop to evaluate problems and plan steps.
* **The Runbook (Long-Term Memory):** A vector database storing past problems, the successful code/tools used to solve them, and metadata metrics (execution cost, success rate).
* **The Loop (Continuous Improvement):** After tasks are completed, an offline "dreaming/consolidation" cycle summarizes the logs, extracts generalized strategies, and updates the runbook.
* **Tool Creation:** The ability to dynamically write, execute, and save Python scripts in a secure sandbox to expand her own capabilities.

## 2. Local Technology Stack
To achieve AGI-adjacent capabilities offline, the system relies on a Sequential Model-Sharing architecture to maximize hardware efficiency.

* **Orchestration Framework:** LangGraph (Handles the Directed Acyclic Graph, state transitions, and cyclical retry loops).
* **Inference Engine:** Ollama (Handles layer-splitting across multiple GPUs).
* **Vector Database:** ChromaDB (Local, persistent storage for the runbook).
* **Reasoning Model:** Llama 3 (8B) or Qwen 2.5 (14B) via 4-bit/8-bit quantization.
* **Embedding Model:** Nomic-Embed-Text (For fast, lightweight vector indexing).
* **Sandboxing:** Docker SDK / Python `subprocess` (For secure tool execution).

## 3. Hardware Preparation
This system is optimized for a 22GB VRAM pool to support a 16k+ token context window and quantized reasoning models.

* **GPU Verification:** Before initiating the heavy LangGraph loops, ensure the EVGA FTW3 Ultra is fully tested, seated properly, and stable alongside the existing card.
* **VRAM Allocation:** Ollama will automatically split the layers across both 2080 Ti cards. Monitor VRAM usage during the first few loops to ensure the context window doesn't cause Out-Of-Memory (OOM) errors.

## 4. Phased Development Roadmap

### Phase 1: The Core Loop (ReAct Foundation)
* **Goal:** Establish a single-agent LangGraph state machine that can think, use a hardcoded tool, and return an answer.
* **Tasks:**
    * Define the `AgentState` dictionary.
    * Integrate Ollama via `langchain-community`.
    * Give the agent 2 safe, static tools (e.g., calculator, web search).
    * Build the ReAct logic to prevent infinite looping.

### Phase 2: The Memory Layer (Static Runbook)
* **Goal:** Give A.U.R.A. the ability to recall past solutions before attempting to solve a problem from scratch.
* **Tasks:**
    * Initialize local ChromaDB.
    * Manually insert 3-5 JSON "Runbook Entries" (Problem statement, strategy, tools used).
    * Update the entry node of the graph: A.U.R.A. must query ChromaDB for semantic matches *before* generating a plan.

### Phase 3: Automated Consolidation (Self-Improvement)
* **Goal:** Automate the population of the runbook so the agent learns over time.
* **Tasks:**
    * Build a "Consolidator" script that runs independently of the main loop.
    * Configure it to parse the day's successful interaction logs.
    * Use the LLM to extract the core strategy and format it into a runbook schema.
    * Embed and push the new knowledge to ChromaDB.

### Phase 4: Dynamic Tool Creation & Sandboxing
* **Goal:** Allow A.U.R.A. to write and test her own code to solve novel problems.
* **Tasks:**
    * Set up a secure execution environment (Docker container).
    * Create an `execute_python_code` tool.
    * Implement "LLM-as-a-Judge" metrics: Evaluate the `stdout`/`stderr` of the executed code. If it fails, feed the error back to A.U.R.A. for a maximum of 3 retries.

### Phase 5: Multi-Agent Orchestration & HITL
* **Goal:** Split the cognitive load into distinct roles and enforce enterprise-grade safety.
* **Tasks:**
    * Transition from a single-agent graph to a multi-node graph:
        * **Supervisor:** Routes tasks and manages the big picture.
        * **Builder:** Writes the code and generates tools.
        * **Reviewer/QA:** Critiques the Builder's work.
    * Implement **Human-in-the-Loop (HITL):** Add an interrupt node in LangGraph before any code is executed outside the sandbox, requiring a manual `Y/N` terminal input.

## 5. Security & Safety Guidelines
* **Never bypass the sandbox** when executing dynamically generated code.
* Implement strict step-budgets (e.g., max 5 tool calls per loop) to act as a circuit breaker against infinite hallucination loops.
* Critical external interactions (file system modifications, API calls to paid services) must always route through the HITL approval gateway.
