# A.U.R.A. (Autonomous Updating & Recursive Agent)

A.U.R.A. is an experimental, fully local cognitive architecture designed to move beyond static scripts. She is a self-improving, multi-agent system that learns from her successes and failures, writes her own tools, and stores these learned skills in a persistent vector-based "runbook" for future retrieval.

Designed to run entirely offline, A.U.R.A. bridges the gap between frontier agentic research and consumer-grade hardware.

## 🧠 Core Philosophy
Traditional LLM agents rely on massive, hardcoded system prompts and suffer from amnesia between sessions. A.U.R.A. implements an evolutionary approach to problem-solving:
1. **Act:** Attempt to solve a problem using a ReAct (Reason + Act) loop.
2. **Reflect:** Grade the execution based on confidence, token efficiency, and accuracy.
3. **Consolidate:** Extract the generalized strategy and save it to a long-term memory vector database.
4. **Retrieve:** When faced with a similar problem in the future, pull the optimized solution from the "runbook" instead of reasoning from scratch.

## 🏗️ Architecture & Tech Stack

A.U.R.A. utilizes a "Sequential Model-Sharing" approach to maximize hardware efficiency, hot-swapping agent personas (Supervisor, Builder, Reviewer) while keeping a single LLM loaded in memory.

* **Orchestration:** [LangGraph](https://github.com/langchain-ai/langgraph) (State management, cyclic graphs, and Human-in-the-Loop gateways)
* **Inference Engine:** [Ollama](https://ollama.com/)
* **Reasoning Model:** Llama 3 (8B) / Qwen 2.5 (14B)
* **Embedding Model:** Nomic-Embed-Text
* **Vector Runbook (Memory):** [ChromaDB](https://www.trychroma.com/) (Local)

## 💻 Hardware Requirements

This project is optimized for local execution on enthusiast-grade workstations. The architecture targets a ~22GB VRAM sweet spot. 
* **Target Spec:** Dual 11GB GPUs (e.g., 2x RTX 2080 Ti) running layer-splitting via Ollama. 
* This provides enough VRAM to comfortably host an 8B–14B parameter quantized reasoning model, a lightweight embedding model, and maintain a 16k+ token context window for deep reasoning traces.

## 🚀 Getting Started

### 1. Prerequisites
Ensure you have Python 3.10+ and [Ollama](https://ollama.com/) installed on your system.

Pull the required local models:
```bash
ollama run llama3
ollama pull nomic-embed-text
