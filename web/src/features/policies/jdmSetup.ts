/** 本地 WASM 提供编辑期表达式提示；正式求值仍由后端 PolicyRunner / ZEN 完成。 */
import "@gorules/jdm-editor/dist/style.css";
import initialize from "@gorules/zen-engine-wasm";
import wasmUrl from "@gorules/zen-engine-wasm/dist/zen_engine_wasm_bg.wasm?url";
await initialize(wasmUrl);
