//! Single-file Runtime Command Registry for SpadeScript.
//!
//! ============================================================================
//! HOW TO ADD A NEW RUNTIME COMMAND WITHOUT EDITING THE COMPILER OR VM:
//!   1. Write a handler function `fn cmd_your_name(...) -> Result<Value, SpadeError>`
//!   2. Add 1 `CommandDef { ... }` entry to `COMMANDS` below.
//!   3. Done! It automatically works in scripts, `.ssbc`, `check`, and namespaces
//!      (use `"ns.name"` to auto-create a namespace `ns.name[...]`).
//! ============================================================================

use crate::span::SpadeError;
use crate::vm::{ListData, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
#[cfg(not(target_arch = "wasm32"))]
use std::time::{SystemTime, UNIX_EPOCH};

pub type CommandHandler = fn(
    receiver: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError>;

pub struct CommandDef {
    pub name: &'static str,
    pub doc: &'static str,
    pub handler: CommandHandler,
    /// Optional C expression emitter for Native AOT (`codegen_c.rs`).
    /// If `None`, Native AOT cleanly falls back to the FastVM when this command is used.
    pub c_emit: Option<fn(args: &[String]) -> Result<String, SpadeError>>,
}

pub const COMMANDS: &[CommandDef] = &[
    CommandDef {
        name: "now_ms",
        doc: "Returns current Unix epoch time in milliseconds (int).",
        handler: cmd_now_ms,
        c_emit: None,
    },
    CommandDef {
        name: "env_get",
        doc: "Reads environment variable `env_get[\"NAME\" | default: \"\"]`.",
        handler: cmd_env_get,
        c_emit: None,
    },
    CommandDef {
        name: "sign",
        doc: "Returns -1, 0, or 1 matching the sign of a number.",
        handler: cmd_sign,
        c_emit: Some(c_emit_sign),
    },
    CommandDef {
        name: "join_str",
        doc: "Joins a list into a string: `join_str[list, \", \"]`.",
        handler: cmd_join_str,
        c_emit: None,
    },
    CommandDef {
        name: "list_commands",
        doc: "Returns a list of all registered custom runtime command names.",
        handler: cmd_list_commands,
        c_emit: None,
    },
    CommandDef {
        name: "load_lib",
        doc: "Loads an external .so or .dll shared library: `var lib = [load_lib[\"./lib.so\"]];`.",
        handler: cmd_load_lib,
        c_emit: None,
    },
    CommandDef {
        name: "unload_lib",
        doc: "Unloads a previously loaded .so or .dll handle.",
        handler: cmd_unload_lib,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.run",
        doc: "Internal handler for `lib.run[]`.",
        handler: cmd_plugin_run,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call",
        doc: "Internal handler for `lib.call[\"fn\", ...]`.",
        handler: cmd_plugin_call,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call_direct",
        doc: "Internal handler for `lib.fn[...]`.",
        handler: cmd_plugin_call_direct,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call_c",
        doc: "Internal handler for `lib.call_c[\"fn\", \"ret_ty\", ...]`.",
        handler: cmd_plugin_call_c,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.close",
        doc: "Internal handler for `lib.close[]`.",
        handler: cmd_plugin_close,
        c_emit: None,
    },    CommandDef {
        name: "list.sum",
        doc: "Sums all numbers in a list: [1, 2, 3].sum[].",
        handler: cmd_list_sum,
        c_emit: None,
    },
    CommandDef {
        name: "list.reverse",
        doc: "Returns reversed list: [1, 2, 3].reverse[].",
        handler: cmd_list_reverse,
        c_emit: None,
    },
    CommandDef {
        name: "list.join",
        doc: "Joins list elements into a string: [\"a\", \"b\"].join[\"-\"].",
        handler: cmd_list_join_method,
        c_emit: None,
    },
    CommandDef {
        name: "str.reverse",
        doc: "Reverses a string: \"hello\".reverse[].",
        handler: cmd_str_reverse,
        c_emit: None,
    },
    CommandDef {
        name: "str.starts_with",
        doc: "Checks prefix: \"hello\".starts_with[\"he\"].",
        handler: cmd_str_starts_with,
        c_emit: None,
    },
    CommandDef {
        name: "str.ends_with",
        doc: "Checks suffix: \"hello\".ends_with[\"lo\"].",
        handler: cmd_str_ends_with,
        c_emit: None,
    },
    CommandDef {
        name: "dic.invert",
        doc: "Inverts keys and values of a dictionary.",
        handler: cmd_dic_invert,
        c_emit: None,
    },
    CommandDef {
        name: "int.to_hex",
        doc: "Formats integer as hex string: 255.to_hex[].",
        handler: cmd_int_to_hex,
        c_emit: None,
    },
    CommandDef {
        name: "int.to_bin",
        doc: "Formats integer as binary string: 10.to_bin[].",
        handler: cmd_int_to_bin,
        c_emit: None,
    },
    CommandDef {
        name: "float.round",
        doc: "Rounds float to N decimal digits: 3.14159.round[2].",
        handler: cmd_float_round,
        c_emit: None,
    },

    CommandDef {
        name: "dom.parse",
        doc: "Parses an HTML string into a DOM node (a plain dic): dom.parse[html] or html.parse_html[].",
        handler: crate::dom::cmd_dom_parse,
        c_emit: None,
    },
    CommandDef {
        name: "dom.load",
        doc: "Reads an HTML file and parses it into a DOM node: dom.load[\"page.html\"].",
        handler: crate::dom::cmd_dom_load,
        c_emit: None,
    },
    CommandDef {
        name: "dom.document",
        doc: "Returns the host page document (set by a browser/embedding host).",
        handler: crate::dom::cmd_dom_document,
        c_emit: None,
    },
    CommandDef {
        name: "dom.query",
        doc: "First element matching a CSS selector, or null: dom.query[node, \"a.btn\"].",
        handler: crate::dom::cmd_dom_query,
        c_emit: None,
    },
    CommandDef {
        name: "dom.query_all",
        doc: "List of all elements matching a CSS selector: dom.query_all[node, \"li\"].",
        handler: crate::dom::cmd_dom_query_all,
        c_emit: None,
    },
    CommandDef {
        name: "dom.attr",
        doc: "Attribute value or null: dom.attr[node, \"href\"].",
        handler: crate::dom::cmd_dom_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dom.text",
        doc: "textContent of a node: dom.text[node].",
        handler: crate::dom::cmd_dom_text,
        c_emit: None,
    },
    CommandDef {
        name: "dom.html",
        doc: "Serializes a node back to HTML (outerHTML): dom.html[node].",
        handler: crate::dom::cmd_dom_html,
        c_emit: None,
    },
    CommandDef {
        name: "dom.inner_html",
        doc: "Serializes a node's children to HTML (innerHTML).",
        handler: crate::dom::cmd_dom_inner_html,
        c_emit: None,
    },
    CommandDef {
        name: "dom.elements",
        doc: "Element children of a node (no text nodes).",
        handler: crate::dom::cmd_dom_elements,
        c_emit: None,
    },
    CommandDef {
        name: "dom.classes",
        doc: "List of a node's CSS classes.",
        handler: crate::dom::cmd_dom_classes,
        c_emit: None,
    },
    CommandDef {
        name: "json.parse",
        doc: "Parses JSON text into dics/lists: json.parse[text].",
        handler: crate::dom::cmd_json_parse,
        c_emit: None,
    },
    CommandDef {
        name: "json.stringify",
        doc: "Serializes a dic/list/value to JSON: json.stringify[v | indent: 2].",
        handler: crate::dom::cmd_json_stringify,
        c_emit: None,
    },
    CommandDef {
        name: "str.parse_html",
        doc: "Parses an HTML string into a DOM node: html.parse_html[].",
        handler: crate::dom::cmd_dom_parse,
        c_emit: None,
    },
    CommandDef {
        name: "str.parse_json",
        doc: "Parses JSON text: text.parse_json[].",
        handler: crate::dom::cmd_json_parse,
        c_emit: None,
    },
    CommandDef {
        name: "dic.to_json",
        doc: "Serializes a dic to JSON: d.to_json[] (named indent: N).",
        handler: crate::dom::cmd_json_stringify,
        c_emit: None,
    },
    CommandDef {
        name: "list.to_json",
        doc: "Serializes a list to JSON: l.to_json[] (named indent: N).",
        handler: crate::dom::cmd_json_stringify,
        c_emit: None,
    },
    CommandDef {
        name: "dic.query",
        doc: "DOM node: first element matching a CSS selector, or null.",
        handler: crate::dom::cmd_dom_query,
        c_emit: None,
    },
    CommandDef {
        name: "dic.query_all",
        doc: "DOM node: all elements matching a CSS selector.",
        handler: crate::dom::cmd_dom_query_all,
        c_emit: None,
    },
    CommandDef {
        name: "dic.attr",
        doc: "DOM node: attribute value or null.",
        handler: crate::dom::cmd_dom_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dic.html",
        doc: "DOM node: outerHTML.",
        handler: crate::dom::cmd_dom_html,
        c_emit: None,
    },
    CommandDef {
        name: "dic.inner_html",
        doc: "DOM node: innerHTML.",
        handler: crate::dom::cmd_dom_inner_html,
        c_emit: None,
    },
    CommandDef {
        name: "dic.elements",
        doc: "DOM node: element children only.",
        handler: crate::dom::cmd_dom_elements,
        c_emit: None,
    },
    CommandDef {
        name: "dic.classes",
        doc: "DOM node: list of CSS classes.",
        handler: crate::dom::cmd_dom_classes,
        c_emit: None,
    },
    CommandDef {
        name: "dom.fragment",
        doc: "Parses an HTML fragment into a list of text/element nodes.",
        handler: crate::dom::cmd_dom_fragment,
        c_emit: None,
    },
    CommandDef {
        name: "dom.matches",
        doc: "True if the node itself matches a CSS selector: dom.matches[node, \"a.btn\"].",
        handler: crate::dom::cmd_dom_matches,
        c_emit: None,
    },
    CommandDef {
        name: "dom.by_id",
        doc: "Element with a given id, or null.",
        handler: crate::dom::cmd_dom_by_id,
        c_emit: None,
    },
    CommandDef {
        name: "dom.by_tag",
        doc: "List of elements with a given tag name.",
        handler: crate::dom::cmd_dom_by_tag,
        c_emit: None,
    },
    CommandDef {
        name: "dom.by_class",
        doc: "List of elements with a given class.",
        handler: crate::dom::cmd_dom_by_class,
        c_emit: None,
    },
    CommandDef {
        name: "dom.has_class",
        doc: "True if the node has a CSS class.",
        handler: crate::dom::cmd_dom_has_class,
        c_emit: None,
    },
    CommandDef {
        name: "dom.title",
        doc: "The page title text, or null.",
        handler: crate::dom::cmd_dom_title,
        c_emit: None,
    },
    CommandDef {
        name: "dom.links",
        doc: "List of { text, href } for every a[href].",
        handler: crate::dom::cmd_dom_links,
        c_emit: None,
    },
    CommandDef {
        name: "dom.images",
        doc: "List of { src, alt } for every img.",
        handler: crate::dom::cmd_dom_images,
        c_emit: None,
    },
    CommandDef {
        name: "dom.meta",
        doc: "Dic of meta name/property -> content.",
        handler: crate::dom::cmd_dom_meta,
        c_emit: None,
    },
    CommandDef {
        name: "dom.forms",
        doc: "List of forms with their named fields.",
        handler: crate::dom::cmd_dom_forms,
        c_emit: None,
    },
    CommandDef {
        name: "dom.table",
        doc: "Rows of a table as a list of lists of cell text.",
        handler: crate::dom::cmd_dom_table,
        c_emit: None,
    },
    CommandDef {
        name: "dom.records",
        doc: "Rows of a table as dics keyed by the header row.",
        handler: crate::dom::cmd_dom_records,
        c_emit: None,
    },
    CommandDef {
        name: "dom.create",
        doc: "Creates an element: dom.create[\"a\", { \"href\": \"/x\" }, \"text\", child].",
        handler: crate::dom::cmd_dom_create,
        c_emit: None,
    },
    CommandDef {
        name: "dom.append",
        doc: "Appends text/nodes to a node (returns the node).",
        handler: crate::dom::cmd_dom_append,
        c_emit: None,
    },
    CommandDef {
        name: "dom.prepend",
        doc: "Prepends text/nodes to a node (returns the node).",
        handler: crate::dom::cmd_dom_prepend,
        c_emit: None,
    },
    CommandDef {
        name: "dom.remove",
        doc: "Removes a child node from a parent: dom.remove[parent, child] -> bool.",
        handler: crate::dom::cmd_dom_remove,
        c_emit: None,
    },
    CommandDef {
        name: "dom.remove_all",
        doc: "Removes every element matching a selector; returns the count.",
        handler: crate::dom::cmd_dom_remove_all,
        c_emit: None,
    },
    CommandDef {
        name: "dom.set_attr",
        doc: "Sets an attribute (true = boolean attribute, false/null removes it).",
        handler: crate::dom::cmd_dom_set_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dom.remove_attr",
        doc: "Removes an attribute; returns true if it existed.",
        handler: crate::dom::cmd_dom_remove_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dom.set_text",
        doc: "Replaces a node's content with text.",
        handler: crate::dom::cmd_dom_set_text,
        c_emit: None,
    },
    CommandDef {
        name: "dom.set_html",
        doc: "Replaces a node's content by parsing HTML.",
        handler: crate::dom::cmd_dom_set_html,
        c_emit: None,
    },
    CommandDef {
        name: "dom.add_class",
        doc: "Adds CSS class(es) to a node.",
        handler: crate::dom::cmd_dom_add_class,
        c_emit: None,
    },
    CommandDef {
        name: "dom.remove_class",
        doc: "Removes CSS class(es) from a node.",
        handler: crate::dom::cmd_dom_remove_class,
        c_emit: None,
    },
    CommandDef {
        name: "dom.toggle_class",
        doc: "Toggles a CSS class; returns true if it is now present.",
        handler: crate::dom::cmd_dom_toggle_class,
        c_emit: None,
    },
    CommandDef {
        name: "dom.clone",
        doc: "Deep copy of a node.",
        handler: crate::dom::cmd_dom_clone,
        c_emit: None,
    },
    CommandDef {
        name: "dom.refresh",
        doc: "Recomputes every text field in a tree after edits.",
        handler: crate::dom::cmd_dom_refresh,
        c_emit: None,
    },
    CommandDef {
        name: "str.parse_fragment",
        doc: "Parses an HTML fragment into a list of nodes.",
        handler: crate::dom::cmd_dom_fragment,
        c_emit: None,
    },
    CommandDef {
        name: "dic.matches",
        doc: "DOM node: does it match a selector.",
        handler: crate::dom::cmd_dom_matches,
        c_emit: None,
    },
    CommandDef {
        name: "dic.by_id",
        doc: "DOM node: element with an id, or null.",
        handler: crate::dom::cmd_dom_by_id,
        c_emit: None,
    },
    CommandDef {
        name: "dic.by_tag",
        doc: "DOM node: elements with a tag name.",
        handler: crate::dom::cmd_dom_by_tag,
        c_emit: None,
    },
    CommandDef {
        name: "dic.by_class",
        doc: "DOM node: elements with a class.",
        handler: crate::dom::cmd_dom_by_class,
        c_emit: None,
    },
    CommandDef {
        name: "dic.has_class",
        doc: "DOM node: has a CSS class.",
        handler: crate::dom::cmd_dom_has_class,
        c_emit: None,
    },
    CommandDef {
        name: "dic.links",
        doc: "DOM node: list of { text, href } for every a[href].",
        handler: crate::dom::cmd_dom_links,
        c_emit: None,
    },
    CommandDef {
        name: "dic.images",
        doc: "DOM node: list of { src, alt } for every img.",
        handler: crate::dom::cmd_dom_images,
        c_emit: None,
    },
    CommandDef {
        name: "dic.meta",
        doc: "DOM node: dic of meta name/property -> content.",
        handler: crate::dom::cmd_dom_meta,
        c_emit: None,
    },
    CommandDef {
        name: "dic.forms",
        doc: "DOM node: forms with their named fields.",
        handler: crate::dom::cmd_dom_forms,
        c_emit: None,
    },
    CommandDef {
        name: "dic.table",
        doc: "DOM node: table rows as lists of cell text.",
        handler: crate::dom::cmd_dom_table,
        c_emit: None,
    },
    CommandDef {
        name: "dic.records",
        doc: "DOM node: table rows as dics keyed by the header row.",
        handler: crate::dom::cmd_dom_records,
        c_emit: None,
    },
    CommandDef {
        name: "dic.append_child",
        doc: "DOM node: append text/nodes.",
        handler: crate::dom::cmd_dom_append,
        c_emit: None,
    },
    CommandDef {
        name: "dic.prepend_child",
        doc: "DOM node: prepend text/nodes.",
        handler: crate::dom::cmd_dom_prepend,
        c_emit: None,
    },
    CommandDef {
        name: "dic.remove_child",
        doc: "DOM node: remove a child node.",
        handler: crate::dom::cmd_dom_remove,
        c_emit: None,
    },
    CommandDef {
        name: "dic.remove_all",
        doc: "DOM node: remove every element matching a selector.",
        handler: crate::dom::cmd_dom_remove_all,
        c_emit: None,
    },
    CommandDef {
        name: "dic.set_attr",
        doc: "DOM node: set an attribute.",
        handler: crate::dom::cmd_dom_set_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dic.remove_attr",
        doc: "DOM node: remove an attribute.",
        handler: crate::dom::cmd_dom_remove_attr,
        c_emit: None,
    },
    CommandDef {
        name: "dic.set_text",
        doc: "DOM node: replace content with text.",
        handler: crate::dom::cmd_dom_set_text,
        c_emit: None,
    },
    CommandDef {
        name: "dic.set_html",
        doc: "DOM node: replace content by parsing HTML.",
        handler: crate::dom::cmd_dom_set_html,
        c_emit: None,
    },
    CommandDef {
        name: "dic.add_class",
        doc: "DOM node: add CSS class(es).",
        handler: crate::dom::cmd_dom_add_class,
        c_emit: None,
    },
    CommandDef {
        name: "dic.remove_class",
        doc: "DOM node: remove CSS class(es).",
        handler: crate::dom::cmd_dom_remove_class,
        c_emit: None,
    },
    CommandDef {
        name: "dic.toggle_class",
        doc: "DOM node: toggle a CSS class.",
        handler: crate::dom::cmd_dom_toggle_class,
        c_emit: None,
    },
    CommandDef {
        name: "dic.clone_node",
        doc: "DOM node: deep copy.",
        handler: crate::dom::cmd_dom_clone,
        c_emit: None,
    },
    CommandDef {
        name: "dic.refresh",
        doc: "DOM node: recompute every text field in the tree.",
        handler: crate::dom::cmd_dom_refresh,
        c_emit: None,
    },
    CommandDef {
        name: "web.set_html",
        doc: "Browser WASM: sets innerHTML of selector: web.set_html['#app', html].",
        handler: cmd_web_set_html,
        c_emit: None,
    },
    CommandDef {
        name: "web.set_text",
        doc: "Browser WASM: sets textContent of selector: web.set_text['#id', text].",
        handler: cmd_web_set_text,
        c_emit: None,
    },
    CommandDef {
        name: "web.get_value",
        doc: "Browser WASM: reads input/element value: web.get_value['#input'].",
        handler: cmd_web_get_value,
        c_emit: None,
    },
    CommandDef {
        name: "web.on",
        doc: "Browser WASM: binds DOM event to SpadeScript fn: web.on['#btn', 'click', 'on_click'].",
        handler: cmd_web_on,
        c_emit: None,
    },
    CommandDef {
        name: "web.alert",
        doc: "Browser WASM: calls window.alert[msg].",
        handler: cmd_web_alert,
        c_emit: None,
    },
    CommandDef {
        name: "server.start",
        doc: "Starts built-in HTTP server: server.start[8080 | host: '127.0.0.1', wasm_dir: 'web'].",
        handler: crate::web_server::cmd_server_start,
        c_emit: None,
    },
    CommandDef {
        name: "server.next",
        doc: "Waits for next HTTP request and returns a dic with id, method, path, query, form, headers, body.",
        handler: crate::web_server::cmd_server_next,
        c_emit: None,
    },
    CommandDef {
        name: "server.html",
        doc: "Replies with HTML: server.html[req, html | status: 200].",
        handler: crate::web_server::cmd_server_html,
        c_emit: None,
    },
    CommandDef {
        name: "server.text",
        doc: "Replies with plain text: server.text[req, text | status: 200].",
        handler: crate::web_server::cmd_server_text,
        c_emit: None,
    },
    CommandDef {
        name: "server.json",
        doc: "Replies with JSON: server.json[req, value | status: 200].",
        handler: crate::web_server::cmd_server_json,
        c_emit: None,
    },
    CommandDef {
        name: "server.redirect",
        doc: "Replies with HTTP redirect (default 303 See Other for POST/Redirect/Get): server.redirect[req, '/'].",
        handler: crate::web_server::cmd_server_redirect,
        c_emit: None,
    },
    CommandDef {
        name: "server.send",
        doc: "Replies with raw HTTP response: server.send[req, status, content_type, body].",
        handler: crate::web_server::cmd_server_send,
        c_emit: None,
    },
    CommandDef {
        name: "server.send_file",
        doc: "Serves a static file with inferred MIME type: server.send_file[req, path].",
        handler: crate::web_server::cmd_server_send_file,
        c_emit: None,
    },
    CommandDef {
        name: "server.app",
        doc: "Mode 2 (WASM client): sends an HTML page that auto-boots client SpadeScript code: server.app[req, title, code].",
        handler: crate::web_server::cmd_server_app,
        c_emit: None,
    },
    CommandDef {
        name: "server.stop",
        doc: "Stops the built-in HTTP server.",
        handler: crate::web_server::cmd_server_stop,
        c_emit: None,
    },
    CommandDef { name: "tcp.listen", doc: "Binds a TCP listener: tcp.listen[8000 | host: '0.0.0.0'].", handler: crate::tcp::cmd_tcp_listen, c_emit: None },
    CommandDef { name: "tcp.connect", doc: "Connects to a TCP server: tcp.connect[host, port | timeout_ms: 5000].", handler: crate::tcp::cmd_tcp_connect, c_emit: None },
    CommandDef { name: "tcp.accept", doc: "Accepts a TCP client: tcp.accept[listener_id | timeout_ms: 0].", handler: crate::tcp::cmd_tcp_accept, c_emit: None },
    CommandDef { name: "tcp.read", doc: "Reads up to N bytes from TCP socket as raw.", handler: crate::tcp::cmd_tcp_read, c_emit: None },
    CommandDef { name: "tcp.read_exact", doc: "Reads exactly N bytes from TCP socket as raw.", handler: crate::tcp::cmd_tcp_read_exact, c_emit: None },
    CommandDef { name: "tcp.read_varint", doc: "Reads a VarInt from TCP socket (null on clean EOF).", handler: crate::tcp::cmd_tcp_read_varint, c_emit: None },
    CommandDef { name: "tcp.write", doc: "Writes raw bytes or UTF-8 string to TCP socket.", handler: crate::tcp::cmd_tcp_write, c_emit: None },
    CommandDef { name: "tcp.peer", doc: "Returns peer address string of TCP connection.", handler: crate::tcp::cmd_tcp_peer, c_emit: None },
    CommandDef { name: "tcp.close", doc: "Closes a TCP listener or connection handle.", handler: crate::tcp::cmd_tcp_close, c_emit: None },
    CommandDef { name: "bin.pack_varint", doc: "Encodes int32 as VarInt bytes (raw).", handler: crate::tcp::cmd_bin_pack_varint, c_emit: None },
    CommandDef { name: "bin.read_varint", doc: "Decodes VarInt from raw -> {value, next}.", handler: crate::tcp::cmd_bin_read_varint, c_emit: None },
    CommandDef { name: "bin.pack_str", doc: "Encodes VarInt-length-prefixed UTF-8 string.", handler: crate::tcp::cmd_bin_pack_str, c_emit: None },
    CommandDef { name: "bin.read_str", doc: "Decodes VarInt-length-prefixed UTF-8 string -> {value, next}.", handler: crate::tcp::cmd_bin_read_str, c_emit: None },
    CommandDef { name: "bin.pack_u8", doc: "Encodes uint8 as raw.", handler: crate::tcp::cmd_bin_pack_u8, c_emit: None },
    CommandDef { name: "bin.read_u8", doc: "Decodes uint8 -> {value, next}.", handler: crate::tcp::cmd_bin_read_u8, c_emit: None },
    CommandDef { name: "bin.pack_u16", doc: "Encodes big-endian uint16 as raw.", handler: crate::tcp::cmd_bin_pack_u16, c_emit: None },
    CommandDef { name: "bin.read_u16", doc: "Decodes big-endian uint16 -> {value, next}.", handler: crate::tcp::cmd_bin_read_u16, c_emit: None },
    CommandDef { name: "bin.pack_i32", doc: "Encodes big-endian int32 as raw.", handler: crate::tcp::cmd_bin_pack_i32, c_emit: None },
    CommandDef { name: "bin.read_i32", doc: "Decodes big-endian int32 -> {value, next}.", handler: crate::tcp::cmd_bin_read_i32, c_emit: None },
    CommandDef { name: "bin.pack_i64", doc: "Encodes big-endian int64 as raw.", handler: crate::tcp::cmd_bin_pack_i64, c_emit: None },
    CommandDef { name: "bin.read_i64", doc: "Decodes big-endian int64 -> {value, next}.", handler: crate::tcp::cmd_bin_read_i64, c_emit: None },
    CommandDef { name: "bin.concat", doc: "Concatenates raw/str values into one raw buffer.", handler: crate::tcp::cmd_bin_concat, c_emit: None },
    CommandDef { name: "bin.slice", doc: "Slices raw buffer: bin.slice[raw, start, end].", handler: crate::tcp::cmd_bin_slice, c_emit: None },
    CommandDef { name: "bin.len", doc: "Returns byte length of raw or str.", handler: crate::tcp::cmd_bin_len, c_emit: None },
    CommandDef { name: "bin.raw_to_str", doc: "Decodes raw UTF-8 bytes to str.", handler: crate::tcp::cmd_bin_raw_to_str, c_emit: None },
];

pub fn lookup_command(name: &str) -> Option<&'static CommandDef> {
    COMMANDS.iter().find(|c| c.name == name)
}

/// Collects dotted commands (e.g. `"sys.env"`) under namespace `"sys"`.
pub fn namespace_members(ns: &str) -> Vec<(&'static str, &'static str)> {
    let prefix = format!("{ns}.");
    COMMANDS
        .iter()
        .filter_map(|c| c.name.strip_prefix(&prefix).map(|member| (member, c.name)))
        .collect()
}

pub fn dispatch_command(
    name: &str,
    receiver: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let def = lookup_command(name)
        .ok_or_else(|| SpadeError::runtime(format!("Unknown custom command '{name}'")))?;
    (def.handler)(receiver, args, named)
}

// ---------------------------------------------------------------------------
// Command Handlers
// ---------------------------------------------------------------------------

fn cmd_now_ms(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    #[cfg(not(target_arch = "wasm32"))]
    let ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0);
    #[cfg(target_arch = "wasm32")]
    let ms = crate::wasm_bridge::host_epoch_ms() as i64;
    Ok(Value::Int(ms))
}

fn cmd_env_get(
    _rec: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let key = args
        .first()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("env_get[key] expects a variable name"))?;
    let mut nmap: HashMap<String, Value> = named.into_iter().collect();
    let fallback = nmap
        .remove("default")
        .map(|v| v.to_spade_string())
        .unwrap_or_default();
    let val = std::env::var(&key).unwrap_or(fallback);
    Ok(Value::Str(Rc::new(val)))
}

fn cmd_sign(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = args.first().ok_or_else(|| SpadeError::runtime("sign[x] expects 1 number"))?;
    match v {
        Value::Int(i) => Ok(Value::Int(i.signum())),
        Value::Float(f) => Ok(Value::Int(if *f > 0.0 { 1 } else if *f < 0.0 { -1 } else { 0 })),
        other => Err(SpadeError::runtime(format!("sign[] expects int or float, got {}", other.type_name()))),
    }
}

fn c_emit_sign(args: &[String]) -> Result<String, SpadeError> {
    let a0 = args.first().map(String::as_str).unwrap_or("ss_int(0)");
    Ok(format!(
        "({{ SSVal _sv = ({a0}); double _fv = (_sv.tag == SS_INT) ? (double)_sv.as.i : _sv.as.f; ss_int(_fv > 0.0 ? 1LL : (_fv < 0.0 ? -1LL : 0LL)); }})"
    ))
}

fn cmd_join_str(
    _rec: Option<Value>,
    args: Vec<Value>,
    _named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let Some(Value::List(list_rc)) = args.first() else {
        return Err(SpadeError::runtime("join_str[list, sep] expects a list as arg 1"));
    };
    let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_default();
    let parts: Vec<String> = list_rc
        .borrow()
        .to_vec_cloned()
        .into_iter()
        .map(|v| v.to_spade_string())
        .collect();
    Ok(Value::Str(Rc::new(parts.join(&sep))))
}

fn cmd_list_commands(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let items: Vec<Value> = COMMANDS
        .iter()
        .map(|c| Value::Str(Rc::new(c.name.to_string())))
        .collect();
    Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(items)))))
}

fn cmd_load_lib(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let path = args
        .first()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("load_lib[path] expects a .so or .dll path"))?;
    crate::native_plugin::load_library(&path)
}

fn cmd_unload_lib(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match args.first() {
        Some(Value::Int(id)) => crate::native_plugin::close_library(*id),
        Some(Value::Namespace(ns)) => {
            if let Some(Value::Int(id)) = ns.borrow().members.get("__plugin_lib_id") {
                return crate::native_plugin::close_library(*id);
            }
            Err(SpadeError::runtime("unload_lib[] argument is not a native library handle"))
        }
        _ => Err(SpadeError::runtime("unload_lib[] expects a library handle")),
    }
}

fn plugin_id_from_rec(rec: Option<Value>) -> Result<i64, SpadeError> {
    match rec {
        Some(Value::Int(id)) => Ok(id),
        _ => Err(SpadeError::runtime("Invalid native library receiver")),
    }
}

fn cmd_plugin_run(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    crate::native_plugin::run_library_entry(plugin_id_from_rec(rec)?)
}

fn cmd_plugin_close(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    crate::native_plugin::close_library(plugin_id_from_rec(rec)?)
}

fn cmd_plugin_call(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let id = plugin_id_from_rec(rec)?;
    let mut it = args.into_iter();
    let fn_name = it
        .next()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("lib.call[fn_name, ...] expects a function name"))?;
    let rest: Vec<Value> = it.collect();
    crate::native_plugin::call_library_cval(id, &fn_name, &rest)
}

fn cmd_plugin_call_direct(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime("Invalid direct plugin call receiver"));
    };
    let ld = lrc.borrow();
    let Value::Int(id) = ld.get_checked(0)? else {
        return Err(SpadeError::runtime("Invalid plugin id"));
    };
    let fn_name = ld.get_checked(1)?.to_spade_string();
    crate::native_plugin::call_library_cval(id, &fn_name, &args)
}

fn cmd_plugin_call_c(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let id = plugin_id_from_rec(rec)?;
    let mut it = args.into_iter();
    let fn_name = it
        .next()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("lib.call_c[fn_name, ret_type, ...] expects a function name"))?;
    let ret_ty = it
        .next()
        .map(|v| v.to_spade_string())
        .unwrap_or_else(|| "i64".to_string());
    let rest: Vec<Value> = it.collect();
    crate::native_plugin::call_library_raw_c(id, &fn_name, &ret_ty, &rest)
}

fn cmd_list_sum(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".sum[] expects list receiver"));
    };
    let mut is_float = false;
    let mut sum_f = 0.0f64;
    let mut sum_i = 0i64;
    for v in lrc.borrow().to_vec_cloned() {
        match v {
            Value::Int(i) => { sum_i += i; sum_f += i as f64; }
            Value::Float(f) => { is_float = true; sum_f += f; }
            _ => return Err(SpadeError::runtime(".sum[] elements must be int or float")),
        }
    }
    if is_float { Ok(Value::Float(sum_f)) } else { Ok(Value::Int(sum_i)) }
}

fn cmd_list_reverse(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".reverse[] expects list receiver"));
    };
    let mut items = lrc.borrow().to_vec_cloned();
    items.reverse();
    Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(items)))))
}

fn cmd_list_join_method(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".join[] expects list receiver"));
    };
    let sep = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    let s: Vec<String> = lrc.borrow().to_vec_cloned().into_iter().map(|v| v.to_spade_string()).collect();
    Ok(Value::Str(Rc::new(s.join(&sep))))
}

fn cmd_str_reverse(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let rev: String = s.chars().rev().collect();
    Ok(Value::Str(Rc::new(rev)))
}

fn cmd_str_starts_with(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let pat = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    Ok(Value::Bool(s.starts_with(&pat)))
}

fn cmd_str_ends_with(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let pat = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    Ok(Value::Bool(s.ends_with(&pat)))
}

fn cmd_dic_invert(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::Dic(drc)) = rec else {
        return Err(SpadeError::runtime(".invert[] expects dic receiver"));
    };
    let out: Vec<(String, Value)> = drc.borrow().iter().map(|(k, v)| (v.to_spade_string(), Value::Str(Rc::new(k.clone())))).collect();
    Ok(Value::Dic(Rc::new(RefCell::new(out))))
}

fn cmd_int_to_hex(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match rec {
        Some(Value::Int(i)) => Ok(Value::Str(Rc::new(format!("{i:#x}")))),
        _ => Err(SpadeError::runtime(".to_hex[] expects int receiver")),
    }
}

fn cmd_int_to_bin(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match rec {
        Some(Value::Int(i)) => Ok(Value::Str(Rc::new(format!("{i:#b}")))),
        _ => Err(SpadeError::runtime(".to_bin[] expects int receiver")),
    }
}

fn cmd_float_round(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let val = match rec {
        Some(Value::Float(f)) => f,
        Some(Value::Int(i)) => i as f64,
        _ => return Err(SpadeError::runtime(".round[] expects float/int receiver")),
    };
    let digits = args.first().and_then(|v| match v { Value::Int(i) => Some(*i as i32), _ => None }).unwrap_or(0);
    let factor = 10.0f64.powi(digits);
    let rounded = (val * factor).round() / factor;
    Ok(Value::Float(rounded))
}


fn cmd_web_set_html(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    if args.len() < 2 {
        return Err(SpadeError::runtime("web.set_html[selector, html] requires 2 arguments"));
    }
    crate::wasm_bridge::dom_set_html(&args[0].to_spade_string(), &args[1].to_spade_string())?;
    Ok(Value::Null)
}

fn cmd_web_set_text(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    if args.len() < 2 {
        return Err(SpadeError::runtime("web.set_text[selector, text] requires 2 arguments"));
    }
    crate::wasm_bridge::dom_set_text(&args[0].to_spade_string(), &args[1].to_spade_string())?;
    Ok(Value::Null)
}

fn cmd_web_get_value(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let sel = args.first().ok_or_else(|| SpadeError::runtime("web.get_value[selector] requires 1 argument"))?.to_spade_string();
    let v = crate::wasm_bridge::dom_get_value(&sel)?;
    Ok(Value::Str(Rc::new(v)))
}

fn cmd_web_on(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    if args.len() < 3 {
        return Err(SpadeError::runtime("web.on[selector, event, fn_name] requires 3 arguments"));
    }
    crate::wasm_bridge::dom_on(
        &args[0].to_spade_string(),
        &args[1].to_spade_string(),
        &args[2].to_spade_string(),
    )?;
    Ok(Value::Null)
}

fn cmd_web_alert(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let msg = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    crate::wasm_bridge::host_alert(&msg)?;
    Ok(Value::Null)
}
