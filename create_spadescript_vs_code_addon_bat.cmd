@echo off
setlocal EnableDelayedExpansion

REM ============================================================================
REM SpadeScript VS Code Addon Generator (Windows Batch / .bat)
REM Pure SpadeScript language syntax highlighting, auto-fill completions,
REM hover docs, and snippets for .ss and .ssbc files (no Godot bloat).
REM ============================================================================

set "ROOT_DIR=%~1"
if "%ROOT_DIR%"=="" set "ROOT_DIR=%CD%"

set "EXT_DIR=%ROOT_DIR%\vscode-spadescript"

if not exist "%EXT_DIR%\syntaxes" mkdir "%EXT_DIR%\syntaxes"
if not exist "%EXT_DIR%\snippets" mkdir "%EXT_DIR%\snippets"

REM 1. Extension Manifest (package.json)
(
echo {
echo   "name": "spadescript-syntax",
echo   "displayName": "SpadeScript Language Syntax ^& Auto-Fill",
echo   "description": "Syntax highlighting, auto-fill completions, hover docs, and snippets for the SpadeScript language (.ss / .ssbc).",
echo   "version": "0.3.0",
echo   "publisher": "spadescript",
echo   "license": "MIT",
echo   "engines": {
echo     "vscode": "^1.75.0"
echo   },
echo   "categories": [
echo     "Programming Languages",
echo     "Snippets"
echo   ],
echo   "activationEvents": [
echo     "onLanguage:spadescript"
echo   ],
echo   "main": "./extension.js",
echo   "contributes": {
echo     "languages": [
echo       {
echo         "id": "spadescript",
echo         "aliases": [
echo           "SpadeScript",
echo           "spadescript"
echo         ],
echo         "extensions": [
echo           ".ss",
echo           ".ssbc"
echo         ],
echo         "configuration": "./language-configuration.json"
echo       }
echo     ],
echo     "grammars": [
echo       {
        "language": "spadescript",
        "scopeName": "source.spadescript",
        "path": "./syntaxes/spadescript.tmLanguage.json"
      }
    ],
    "snippets": [
      {
        "language": "spadescript",
        "path": "./snippets/spadescript.code-snippets.json"
      }
    ],
    "commands": [
      {
        "command": "spadescript.applyScreenshotColors",
        "title": "SpadeScript: Apply Screenshot Function & Keyword Colors"
      }
    ]
  }
}
) > "%EXT_DIR%\package.json"

if errorlevel 1 (
echo [ERROR] Failed to write package.json
exit /b 1
)

REM 2. Language Configuration (comments, brackets, auto-closing pairs)
(
echo {
echo   "comments": {
echo     "lineComment": "//",
echo     "blockComment": [
echo       "/*",
echo       "*/"
echo     ]
echo   },
echo   "brackets": [
echo     [
echo       "{",
echo       "}"
echo     ],
echo     [
echo       "[",
echo       "]"
echo     ],
echo     [
echo       "(",
echo       ")"
echo     ]
echo   ],
echo   "autoClosingPairs": [
echo     {
echo       "open": "{",
echo       "close": "}",
echo       "notIn": [
echo         "string"
echo       ]
     },
     {
       "open": "[",
       "close": "]",
       "notIn": [
         "string"
       ]
     },
     {
       "open": "(",
       "close": ")",
       "notIn": [
         "string"
       ]
     },
     {
       "open": "\"",
       "close": "\"",
       "notIn": [
         "string"
       ]
     },
     {
       "open": "'",
       "close": "'",
       "notIn": [
         "string",
         "comment"
       ]
     }
   ],
   "surroundingPairs": [
     [
       "{",
       "}"
     ],
     [
       "[",
       "]"
     ],
     [
       "(",
       ")"
     ],
     [
       "\"",
       "\""
     ],
     [
       "'",
       "'"
     ]
   ],
   "indentationRules": {
     "increaseIndentPattern": "^\\s*(define|program|if|elif|else|while|for|do|attempt|handle)\\b.*\\{\\s*$",
     "decreaseIndentPattern": "^\\s*\\}\\s*\\;?\\s*$"
   }
 }
) > "%EXT_DIR%\language-configuration.json"

if errorlevel 1 (
echo [ERROR] Failed to write language-configuration.json
exit /b 1
)

REM 3. TextMate Grammar for core SpadeScript language only
(
echo {
echo   "$schema": "https://raw.githubusercontent.com/martinring/tmlanguage/master/tmlanguage.json",
echo   "name": "SpadeScript",
echo   "scopeName": "source.spadescript",
echo   "patterns": [
echo     {
echo       "include": "#comments"
echo     },
echo     {
echo       "include": "#strings"
echo     },
echo     {
echo       "include": "#keywords-storage"
echo     },
echo     {
echo       "include": "#keywords-control"
echo     },
echo     {
echo       "include": "#keywords-operators"
echo     },
echo     {
echo       "include": "#functions-by-family"
echo     },
echo     {
echo       "include": "#methods"
echo     },
echo     {
echo       "include": "#numbers"
echo     },
echo     {
echo       "include": "#identifiers"
echo     },
echo     {
echo       "include": "#punctuation"
echo     }
   ],
   "repository": {
     "comments": {
       "patterns": [
         {
           "name": "comment.line.double-slash.spadescript",
           "match": "//.*$"
         },
         {
           "name": "comment.block.spadescript",
           "begin": "/\\*",
           "end": "\\*/"
         }
       ]
     },
     "strings": {
       "patterns": [
         {
           "name": "string.quoted.double.spadescript",
           "begin": "\"",
           "end": "\"",
           "patterns": [
             {
               "name": "constant.character.escape.spadescript",
               "match": "\\\\."
             }
           ]
         },
         {
           "name": "string.quoted.single.spadescript",
           "begin": "'",
           "end": "'",
           "patterns": [
             {
               "name": "constant.character.escape.spadescript",
               "match": "\\\\."
             }
           ]
         }
       ]
     },
     "keywords-storage": {
       "patterns": [
         {
           "name": "storage.type.function.spadescript",
           "match": "\\b(define|program|initalize|var|varible|lock|return)\\b"
         },
         {
           "name": "storage.type.primitive.spadescript",
           "match": "\\b(int|float|str|bool|list|dic|raw|null)\\b"
         }
       ]
     },
     "keywords-control": {
       "patterns": [
         {
           "name": "keyword.control.flow.spadescript",
           "match": "\\b(while|if|elif|else|for|do|break|continue|attempt|handle|then)\\b"
         }
       ]
     },
     "keywords-operators": {
       "patterns": [
         {
           "name": "keyword.operator.word.spadescript",
           "match": "\\b(Is|is|And|and|Or|or|Not|not|in)\\b"
         },
         {
           "name": "keyword.operator.symbolic.spadescript",
           "match": "(\\||\\+|-|\\*|/|%|==|!=|<=|>=|<|>|=|!)"
         }
       ]
     },
     "functions-by-family": {
       "patterns": [
         {
           "name": "support.function.builtin.core.spadescript",
           "match": "\\b(write|Num|num|len|typeof|input|pause|wait|seconds|gc|cores|branch|branch_event|join|random)\\b(?=\\s*[\\(\\[])"
         },
         {
           "name": "support.function.stdlib.spadescript",
           "match": "\\b(sqrt|abs|pow|floor|ceil|sin|cos|upper|lower|split|trim)\\b(?=\\s*[\\(\\[])"
         },
         {
           "name": "entity.name.function.custom.spadescript",
           "match": "\\b[A-Za-z_][A-Za-z0-9_]*\\b(?=\\s*[\\(\\[])"
         }
       ]
     },
     "methods": {
       "patterns": [
         {
           "name": "support.function.method.spadescript",
           "match": "(?<=\\.)(add|append|pop|remove|clear|sort|len|length|keys|has)\\b(?=\\s*\\[)"
         }
       ]
     },
     "numbers": {
       "patterns": [
         {
           "name": "constant.numeric.float.spadescript",
           "match": "\\b[0-9]+\\.[0-9]+\\b"
         },
         {
           "name": "constant.numeric.integer.spadescript",
           "match": "\\b[0-9]+\\b"
         }
       ]
     },
     "identifiers": {
       "patterns": [
         {
           "name": "variable.other.spadescript",
           "match": "\\b[A-Za-z_][A-Za-z0-9_]*\\b"
         }
       ]
     },
     "punctuation": {
       "patterns": [
         {
           "name": "punctuation.terminator.statement.spadescript",
           "match": ";"
         },
         {
           "name": "punctuation.separator.comma.spadescript",
           "match": ","
         },
         {
           "name": "punctuation.accessor.dot.spadescript",
           "match": "\\."
         },
         {
           "name": "meta.brace.curly.spadescript",
           "match": "[\\{\\}]"
         },
         {
           "name": "meta.brace.round.spadescript",
           "match": "[\\(\\)]"
         },
         {
           "name": "meta.brace.square.spadescript",
           "match": "[\\[\\]]"
         }
       ]
     }
   }
 }
) > "%EXT_DIR%\syntaxes\spadescript.tmLanguage.json"

if errorlevel 1 (
echo [ERROR] Failed to write spadescript.tmLanguage.json
exit /b 1
)

REM 4. Extension Host (extension.js) for core SpadeScript auto-fill & hover docs
(
echo const vscode = require('vscode'^);
echo.
echo const CORE_ITEMS = [
echo   { label: 'write', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'write[${1:value}];', doc: 'Prints value followed by a newline to stdout.' },
echo   { label: 'Num', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'Num(${1:0})', doc: 'Numeric literal wrapper / constructor.' },
echo   { label: 'len', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'len[${1:collection}]', doc: 'Returns length of a list, dic, str, or raw buffer.' },
echo   { label: 'typeof', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'typeof[${1:value}]', doc: 'Returns runtime type name as a string.' },
echo   { label: 'input', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'input[${1:"prompt"}]', doc: 'Reads a line of text from stdin.' },
echo   { label: 'pause', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'pause[];', doc: 'Pauses execution.' },
echo   { label: 'wait', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'wait[${1:1}];', doc: 'Sleeps for the specified duration.' },
echo   { label: 'seconds', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'seconds[]', doc: 'Returns elapsed time in seconds.' },
echo   { label: 'gc', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'gc[];', doc: 'Triggers the cycle-collecting garbage collector.' },
echo   { label: 'cores', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'cores[]', doc: 'Returns available logical CPU core count.' },
echo   { label: 'random', kind: vscode.CompletionItemKind.Function, detail: 'Core Built-in', snippet: 'random[${1:0}, ${2:10}]', doc: 'Returns inclusive random integer in [min, max].' },
echo   { label: 'branch', kind: vscode.CompletionItemKind.Function, detail: 'Concurrency', snippet: 'branch[${1:fn_name}, ${2:arg}]', doc: 'Spawns a parallel worker task.' },
echo   { label: 'branch_event', kind: vscode.CompletionItemKind.Function, detail: 'Concurrency', snippet: 'branch_event[${1:ev_name}, ${2:arg}]', doc: 'Spawns an event-driven concurrent task.' },
echo   { label: 'join', kind: vscode.CompletionItemKind.Function, detail: 'Concurrency', snippet: 'join[${1:handle}]', doc: 'Waits for a branched worker handle and returns its result.' },
echo   { label: 'sqrt', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'sqrt[${1:x}]', doc: 'Square root of x.' },
echo   { label: 'abs', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'abs[${1:x}]', doc: 'Absolute value of x.' },
echo   { label: 'pow', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'pow[${1:base}, ${2:exp}]', doc: 'Raises base to exp.' },
echo   { label: 'floor', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'floor[${1:x}]', doc: 'Rounds x down to nearest integer.' },
echo   { label: 'ceil', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'ceil[${1:x}]', doc: 'Rounds x up to nearest integer.' },
echo   { label: 'sin', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'sin[${1:x}]', doc: 'Sine of x in radians.' },
echo   { label: 'cos', kind: vscode.CompletionItemKind.Function, detail: 'ss.math', snippet: 'cos[${1:x}]', doc: 'Cosine of x in radians.' },
echo   { label: 'upper', kind: vscode.CompletionItemKind.Function, detail: 'ss.str', snippet: 'upper[${1:s}]', doc: 'Converts string s to uppercase.' },
echo   { label: 'lower', kind: vscode.CompletionItemKind.Function, detail: 'ss.str', snippet: 'lower[${1:s}]', doc: 'Converts string s to lowercase.' },
echo   { label: 'split', kind: vscode.CompletionItemKind.Function, detail: 'ss.str', snippet: 'split[${1:s}, ${2:","}]', doc: 'Splits string s by delimiter into a list.' },
echo   { label: 'trim', kind: vscode.CompletionItemKind.Function, detail: 'ss.str', snippet: 'trim[${1:s}]', doc: 'Strips leading and trailing whitespace.' }
echo ];
echo.
echo function extractDocumentFunctions(document^) {
echo   const items = [];
echo   const text = document.getText(^);
echo   const regex = /\bdefine\s+([A-Za-z_][A-Za-z0-9_]*)\s*\[([^\]]*)\]/g;
echo   let match;
echo   while ((match = regex.exec(text^)^) !== null^) {
echo     const fnName = match[1];
echo     const params = match[2].trim(^);
echo     const snippetParams = params
echo       ? params.split(','^).map((p, idx^) =^> `\${${idx + 1}:${p.trim(^)}}`^).join(', '^)
echo       : '';
echo     items.push({
echo       label: fnName,
echo       kind: vscode.CompletionItemKind.Function,
echo       detail: `User define [${params}]`,
echo       snippet: `${fnName}[${snippetParams}]`,
echo       doc: `Custom SpadeScript function: define ${fnName}[${params}]`
echo     }^);
echo   }
echo   return items;
echo }
echo.
echo function activate(context^) {
echo   const completionProvider = vscode.languages.registerCompletionItemProvider(
echo     'spadescript',
echo     {
echo       provideCompletionItems(document^) {
echo         const all = [...CORE_ITEMS, ...extractDocumentFunctions(document^)];
echo         return all.map((entry^) =^> {
echo           const item = new vscode.CompletionItem(entry.label, entry.kind^);
echo           item.detail = entry.detail;
echo           item.documentation = new vscode.MarkdownString(entry.doc^);
echo           item.insertText = new vscode.SnippetString(entry.snippet^);
echo           return item;
echo         }^);
echo       }
echo     },
echo     '_'
echo   ^);
echo.
echo   const hoverProvider = vscode.languages.registerHoverProvider('spadescript', {
echo     provideHover(document, position^) {
echo       const range = document.getWordRangeAtPosition(position^);
echo       if (!range^) return null;
echo       const word = document.getText(range^);
echo       const match = [...CORE_ITEMS, ...extractDocumentFunctions(document^)].find(
echo         (item^) =^> item.label === word
echo       ^);
echo       if (!match^) return null;
echo       return new vscode.Hover(
echo         new vscode.MarkdownString(`**${match.label}** *(${match.detail})*\n\n${match.doc}\n\n\`\`\`spadescript\n${match.snippet.replace(/\$\{\d+:([^}]+)\}/g, '$1'^)}\n\`\`\``^)
echo       ^);
echo     }
echo   }^);
echo.
echo   const colorCmd = vscode.commands.registerCommand(
echo     'spadescript.applyScreenshotColors',
echo     async (^) =^> {
echo       const editorConfig = vscode.workspace.getConfiguration('editor'^);
echo       const existing = editorConfig.get('tokenColorCustomizations'^) || {};
echo       const textMateRules = Array.isArray(existing.textMateRules^)
echo         ? existing.textMateRules.filter((r^) =^> !r._spadescriptAddon^)
echo         : [];
echo.
echo       textMateRules.push(
echo         { _spadescriptAddon: true, scope: 'storage.type.function.spadescript', settings: { foreground: '#61AFEF' } },
echo         { _spadescriptAddon: true, scope: 'keyword.control.flow.spadescript', settings: { foreground: '#9AA2B1' } },
echo         { _spadescriptAddon: true, scope: 'keyword.operator.word.spadescript', settings: { foreground: '#E5E5E5' } },
echo         { _spadescriptAddon: true, scope: 'support.function.builtin.core.spadescript', settings: { foreground: '#61AFEF' } },
echo         { _spadescriptAddon: true, scope: 'support.function.stdlib.spadescript', settings: { foreground: '#C678DD' } },
echo         { _spadescriptAddon: true, scope: 'support.function.method.spadescript', settings: { foreground: '#56B6C2' } },
echo         { _spadescriptAddon: true, scope: 'entity.name.function.custom.spadescript', settings: { foreground: '#E06C75' } },
echo         { _spadescriptAddon: true, scope: 'variable.other.spadescript', settings: { foreground: '#D19A66' } },
echo         { _spadescriptAddon: true, scope: 'constant.numeric.integer.spadescript,constant.numeric.float.spadescript', settings: { foreground: '#98C379' } },
echo         { _spadescriptAddon: true, scope: 'string.quoted.double.spadescript,string.quoted.single.spadescript', settings: { foreground: '#98C379' } }
echo       ^);
echo.
echo       await editorConfig.update(
echo         'tokenColorCustomizations',
echo         { ...existing, textMateRules },
echo         vscode.ConfigurationTarget.Global
echo       ^);
echo       vscode.window.showInformationMessage(
echo         'Applied pure SpadeScript screenshot & function colors.'
echo       ^);
echo     }
echo   ^);
echo.
echo   context.subscriptions.push(completionProvider, hoverProvider, colorCmd^);
echo }
echo.
echo function deactivate(^) {}
echo.
echo module.exports = { activate, deactivate };
) > "%EXT_DIR%\extension.js"

if errorlevel 1 (
echo [ERROR] Failed to write extension.js
exit /b 1
)

REM 5. Snippets for pure SpadeScript constructs
(
echo {
echo   "Define Block (Screenshot Style)": {
echo     "prefix": "defparen",
echo     "body": [
echo       "define (\"${1:Test}\"){",
echo       "    $0",
echo       "}"
echo     ],
echo     "description": "Define block using parentheses and curly braces"
echo   },
echo   "Define Function (SpadeScript)": {
echo     "prefix": "defss",
echo     "body": [
echo       "define ${1:func_name}[${2:params}] {",
echo       "    $0",
echo       "    return[${3:null}];",
echo       "};"
echo     ],
echo     "description": "Define a SpadeScript function with square brackets"
echo   },
echo   "Program Entry": {
echo     "prefix": "proginit",
echo     "body": [
echo       "program initalize[] {",
echo       "    $0",
echo       "};"
echo     ],
echo     "description": "SpadeScript program initalize entry block"
echo   },
echo   "Attempt / Handle Block": {
echo     "prefix": "tryhandle",
echo     "body": [
echo       "attempt {",
echo       "    $0",
echo       "} handle ${1:err} {",
echo       "    write[${1:err}];",
echo       "};"
echo     ],
echo     "description": "SpadeScript attempt/handle error block"
echo   }
echo }
) > "%EXT_DIR%\snippets\spadescript.code-snippets.json"

if errorlevel 1 (
echo [ERROR] Failed to write spadescript.code-snippets.json
exit /b 1
)

REM 6. Link or copy into VS Code extensions directory on Windows
set "VSCODE_EXT_DIR=%USERPROFILE%\.vscode\extensions\spadescript.spadescript-syntax-0.3.0"

if exist "%USERPROFILE%\.vscode\extensions" (
  if exist "%VSCODE_EXT_DIR%" rmdir /s /q "%VSCODE_EXT_DIR%"
  mklink /J "%VSCODE_EXT_DIR%" "%EXT_DIR%" >nul 2>&1
  if errorlevel 1 (
    xcopy /e /i /y "%EXT_DIR%" "%VSCODE_EXT_DIR%" >nul
    echo [OK] Copied extension to "%VSCODE_EXT_DIR%"
  ) else (
    echo [OK] Linked extension junction at "%VSCODE_EXT_DIR%"
  )
) else (
  echo [OK] Extension generated at "%EXT_DIR%"
  echo [INFO] Copy "%EXT_DIR%" to "%USERPROFILE%\.vscode\extensions\spadescript.spadescript-syntax-0.3.0" to enable in VS Code.
)

echo [DONE] Pure SpadeScript VS Code addon v0.3.0 ready. Reload VS Code and run "SpadeScript: Apply Screenshot Function ^& Keyword Colors".
exit /b 0