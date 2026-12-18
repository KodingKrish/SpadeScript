use crate::span::Span;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Visibility { Default, Private, Public, Global }

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ValueType {
    Str, Int, List, Dic, Raw, Float, Null, Bool,
    Custom(String),
}

impl ValueType {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "str" | "string" => Some(Self::Str), "int" => Some(Self::Int),
            "list" => Some(Self::List), "dic" => Some(Self::Dic),
            "raw" => Some(Self::Raw), "float" => Some(Self::Float),
            "null" => Some(Self::Null), "bool" => Some(Self::Bool),
            other => Some(Self::Custom(other.to_string())),
        }
    }
    pub fn name(&self) -> &str {
        match self {
            Self::Str => "str", Self::Int => "int", Self::List => "list",
            Self::Dic => "dic", Self::Raw => "raw", Self::Float => "float",
            Self::Null => "null", Self::Bool => "bool", Self::Custom(s) => s.as_str(),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Attribute {
    pub name: String,
    pub args: Vec<CallArg>,
    pub span: Span,
}

pub struct Program { pub statements: Vec<Stmt> }

#[derive(Debug, Clone, PartialEq)]
pub enum ParamSpec { Positional(String), NamedAlias { external_key: String, local_name: String } }

#[derive(Debug, Clone, PartialEq)]
pub struct SubFnBlock { pub name: String, pub body: Vec<Stmt>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct NodeFigDef {
    pub visibility: Visibility, pub name: String, pub inputs: Vec<String>, pub outputs: Vec<String>,
    pub items: Vec<NodeFigItem>, pub custom_fn: Option<Box<FnDecl>>, pub span: Span,
}

#[derive(Debug, Clone, PartialEq)]
pub enum NodeFigItem {
    Math { mode: Expr, in1: Expr, in2: Expr, out_var: Option<String>, label: Option<String> },
    VarNode { name: String, ty: Option<ValueType>, label: Option<String> },
    OutputBind { port: String, value: Expr },
}

#[derive(Debug, Clone, PartialEq)]
pub struct FnDecl {
    pub attributes: Vec<Attribute>,
    pub visibility: Visibility, pub name: String, pub params: Vec<ParamSpec>,
    pub body: Vec<Stmt>, pub subfunctions: Vec<SubFnBlock>, pub label: Option<String>, pub span: Span,
}

#[derive(Debug, Clone, PartialEq)]
pub enum AssignTarget {
    Var(String), Field { object: Expr, field: String }, Index { object: Expr, index: Expr },
}

#[derive(Debug, Clone, PartialEq)]
pub enum Stmt {
    AttributeDirective(Attribute),
    VarDecl {
        attributes: Vec<Attribute>,
        visibility: Visibility, locked: bool, name: String, forced_type: Option<ValueType>,
        init: Option<Expr>, label: Option<String>, span: Span,
    },
    LockVar { name: String, span: Span },
    Assign { target: AssignTarget, value: Expr, span: Span },
    If { branches: Vec<(Option<Expr>, Vec<Stmt>)>, else_branch: Option<Vec<Stmt>>, label: Option<String>, span: Span },
    While { cond: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },
    Loop { count: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },
    ForIn { var_name: String, iterable: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },
    UnpackVarDecl { visibility: Visibility, locked: bool, names: Vec<String>, init: Expr, span: Span },
    Assert { cond: Expr, msg: Option<Expr>, span: Span },
    Break { span: Span },
    Continue { span: Span },
    GotoLine { target_line: Expr, target_col: Expr, stop_at: Option<Expr>, span: Span },
    SetDecl { name: String, cases: Vec<(Expr, Vec<Stmt>)>, span: Span },
    DefineFn(FnDecl),
    Return { value: Option<Expr>, ret_type: Option<ValueType>, span: Span },
    ProgramInit { name: String, body: Vec<Stmt>, label: Option<String>, span: Span },
    GetImport { module: String, alias: Option<String>, span: Span },
    ClassDecl {
        attributes: Vec<Attribute>, visibility: Visibility, name: String, params: Vec<String>, methods: Vec<FnDecl>, span: Span },
    AttemptHandle { try_body: Vec<Stmt>, err_var: String, handle_body: Vec<Stmt>, span: Span },
    EventDecl {
        attributes: Vec<Attribute>, visibility: Visibility, name: String, body: Vec<Stmt>, span: Span },
    RunEvent { name: String, span: Span },
    LabelAssign { visibility: Visibility, label: String, target_var: Option<String>, init: Option<Expr>, span: Span },
    NodeFigDecl(NodeFigDef),
    BracketDef { name: String, params: Vec<String>, body: Vec<Stmt>, span: Span },
    BracketBlockCall { callee: Expr, args: Vec<CallArg>, block: Vec<Stmt>, span: Span },
    DeclareRename { old_name: String, new_name: String, span: Span },
    ApiImport { target: String, alias: Option<String>, span: Span },
    ExprStmt { expr: Expr, span: Span },
}

#[derive(Debug, Clone, PartialEq)]
pub enum CallArg { Positional(Expr), Named { key: String, value: Expr } }

#[derive(Debug, Clone, PartialEq)]
pub struct FileArg { pub key: String, pub value: Expr }

#[derive(Debug, Clone, PartialEq)]
pub enum FStrPart { Text(String), Interp(Expr) }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnaryOp { Neg, Not }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BinaryOp { Add, Sub, Mul, Div, Mod, Pow, In, NotIn, Eq, Neq, Lt, Gt, Lte, Gte, And, Or }

#[derive(Debug, Clone, PartialEq)]
pub enum Expr {
    Spread { expr: Box<Expr>, span: Span },
    Lambda { param: String, body: Box<Expr>, span: Span },
    Int(i64, Span), Float(f64, Span), Str(String, Span), RawStr(String, Span),
    Bool(bool, Span), Null(Span), Ident(String, Span), TypeDefault(ValueType, Span),
    ListLit(Vec<Expr>, Span), DicLit(Vec<(Expr, Expr)>, Span), FString(Vec<FStrPart>, Span),
    Unary { op: UnaryOp, expr: Box<Expr>, span: Span },
    Binary { left: Box<Expr>, op: BinaryOp, right: Box<Expr>, span: Span },
    Member { object: Box<Expr>, field: String, span: Span },
    SafeMember { object: Box<Expr>, field: String, span: Span },
    Ternary { cond: Box<Expr>, then_expr: Box<Expr>, else_expr: Box<Expr>, span: Span },
    NullCoalesce { left: Box<Expr>, right: Box<Expr>, span: Span },
    Match { scrutinee: Box<Expr>, arms: Vec<(Option<Expr>, Expr)>, span: Span },
    Dbg { expr: Box<Expr>, span: Span },
    BracketCall { callee: Box<Expr>, args: Vec<CallArg>, span: Span },
    FileOp { args: Vec<FileArg>, span: Span },
    Cast { expr: Box<Expr>, target: ValueType, span: Span },
    Random { min: Box<Expr>, max: Box<Expr>, seed: Option<Box<Expr>>, span: Span },
    TimerRead { id: Box<Expr>, span: Span },
    TimerCmd { id: Box<Expr>, action: String, span: Span },
    KeyQuery { key: Box<Expr>, query: String, span: Span },
    MouseQuery { axis: String, span: Span },
    SubfunctionName(Span),
    LabelRoot(Span),
    ApiRoot(Span),
    FindExpr { needle: Box<Expr>, haystack: Box<Expr>, span: Span },
    SeparateExpr { target: Box<Expr>, start: Box<Expr>, end: Box<Expr>, span: Span },
    RangeExpr { start: Box<Expr>, end: Box<Expr>, span: Span },
    TypeOf(Box<Expr>, Span),
}

impl Expr {
    pub fn span(&self) -> Span {
        match self {
            Expr::Spread { span, .. } | Expr::Lambda { span, .. } => *span,
            Expr::Int(_, s) | Expr::Float(_, s) | Expr::Str(_, s) | Expr::RawStr(_, s)
            | Expr::Bool(_, s) | Expr::Null(s) | Expr::Ident(_, s) | Expr::TypeDefault(_, s)
            | Expr::ListLit(_, s) | Expr::DicLit(_, s) | Expr::FString(_, s)
            | Expr::Unary { span: s, .. } | Expr::Binary { span: s, .. }
            | Expr::Member { span: s, .. } | Expr::SafeMember { span: s, .. } | Expr::Ternary { span: s, .. } | Expr::NullCoalesce { span: s, .. } | Expr::Match { span: s, .. } | Expr::Dbg { span: s, .. } | Expr::BracketCall { span: s, .. }
            | Expr::FileOp { span: s, .. } | Expr::Cast { span: s, .. }
            | Expr::Random { span: s, .. } | Expr::TimerRead { span: s, .. }
            | Expr::TimerCmd { span: s, .. } | Expr::KeyQuery { span: s, .. }
            | Expr::MouseQuery { span: s, .. } | Expr::SubfunctionName(s)
            | Expr::LabelRoot(s) | Expr::ApiRoot(s) | Expr::FindExpr { span: s, .. }
            | Expr::SeparateExpr { span: s, .. } | Expr::RangeExpr { span: s, .. }
            | Expr::TypeOf(_, s) => *s,
        }
    }
}
