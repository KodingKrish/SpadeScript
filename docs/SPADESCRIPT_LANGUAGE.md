# SpadeScript Language Documentation

Automatically generated and updated whenever SpadeScript finishes compiling.

## Language Overview

- **Functions:** Defined with `define name[args] { ... }` and called with `[...]`.
- **String Escapes:** Supports `\n`, `\t`, `\r`, `\0`, `\"`, `\\`, and hex byte escapes like `\x1b` (ESC) for ANSI colors.
- **Types & Variables:** Supports `var name = [val];`, typed `var name[type] = [val];`, `lock`, and `cast[val, type]`.

## Functions & Keywords

### `add_nums`

- **Category:** Script Function
- **Syntax:** `define add_nums[a, b] { ... }`
- **Easy explanation:** Adds two numbers together

### `attempt`

- **Category:** Error Handling
- **Syntax:** `attempt { ... } handle[err] { ... }`
- **Easy explanation:** Runs code safely and handles errors inside a handle block.

### `cast`

- **Category:** Types
- **Syntax:** `cast[value, target_type]`
- **Easy explanation:** Converts a value into another type such as str, int, float, list, dic, or raw.

### `define`

- **Category:** Core Syntax
- **Syntax:** `define name[arg1, arg2] { ... }`
- **Easy explanation:** Declares a SpadeScript function with bracketed parameters and a braced body.

### `lock`

- **Category:** Variables
- **Syntax:** `lock var name = [val];  // or lock name;`
- **Easy explanation:** Prevents a variable from being changed later in the script.

### `loop`

- **Category:** Control Flow
- **Syntax:** `loop[count] { ... }`
- **Easy explanation:** Runs a block a set number of times.

### `return`

- **Category:** Core Syntax
- **Syntax:** `return[expr] | [type]`
- **Easy explanation:** Returns a value from a function and optionally casts it to a target type.

### `set`

- **Category:** Control Flow
- **Syntax:** `set["name"] { case[1] { ... }; }`
- **Easy explanation:** Defines a case-based block for branching or lookup.

### `while`

- **Category:** Control Flow
- **Syntax:** `while [cond] then { ... }`
- **Easy explanation:** Repeats a block while a condition holds true.

### `write`

- **Category:** I/O
- **Syntax:** `write[value]`
- **Easy explanation:** Prints values and strings (including ANSI escape codes like "\x1b[1;32m") to the console.


## Added Functions

### `sq`

- **Category:** Script Function
- **Syntax:** `define sq[x] { ... }`
- **Easy explanation:** Performs sq in the SpadeScript runtime/language.


## Added Functions

### `greet`

- **Category:** Script Function
- **Syntax:** `define greet[] { ... }`
- **Easy explanation:** Performs greet in the SpadeScript runtime/language.


## Added Functions

### `sub_mul`

- **Category:** Script Function
- **Syntax:** `define sub_mul[a, b, c] { ... }`
- **Easy explanation:** Performs sub mul in the SpadeScript runtime/language.


## Added Functions

### `sum2`

- **Category:** Script Function
- **Syntax:** `define sum2[x, y] { ... }`
- **Easy explanation:** Performs sum2 in the SpadeScript runtime/language.


## Added Functions

### `sign`

- **Category:** Script Function
- **Syntax:** `define sign[n] { ... }`
- **Easy explanation:** Performs sign in the SpadeScript runtime/language.


## Added Functions

### `first_even`

- **Category:** Script Function
- **Syntax:** `define first_even[a, b] { ... }`
- **Easy explanation:** Performs first even in the SpadeScript runtime/language.


## Added Functions

### `fact`

- **Category:** Script Function
- **Syntax:** `define fact[n] { ... }`
- **Easy explanation:** Performs fact in the SpadeScript runtime/language.


## Added Functions

### `tri`

- **Category:** Script Function
- **Syntax:** `define tri[n] { ... }`
- **Easy explanation:** Performs tri in the SpadeScript runtime/language.


## Added Functions

### `even_step`

- **Category:** Script Function
- **Syntax:** `define even_step[n] { ... }`
- **Easy explanation:** Performs even step in the SpadeScript runtime/language.


## Added Functions

### `down_a`

- **Category:** Script Function
- **Syntax:** `define down_a[k] { ... }`
- **Easy explanation:** Performs down a in the SpadeScript runtime/language.


## Added Functions

### `inf_rec`

- **Category:** Script Function
- **Syntax:** `define inf_rec[d] { ... }`
- **Easy explanation:** Performs inf rec in the SpadeScript runtime/language.


## Added Functions

### `risky`

- **Category:** Script Function
- **Syntax:** `define risky[v] { ... }`
- **Easy explanation:** Performs risky in the SpadeScript runtime/language.


## Added Functions

### `ok_fn`

- **Category:** Script Function
- **Syntax:** `define ok_fn[v] { ... }`
- **Easy explanation:** Performs ok fn in the SpadeScript runtime/language.


## Added Functions

### `acc_sum`

- **Category:** Script Function
- **Syntax:** `define acc_sum[k] { ... }`
- **Easy explanation:** Performs acc sum in the SpadeScript runtime/language.


## Added Functions

### `fib_step`

- **Category:** Script Function
- **Syntax:** `define fib_step[n] { ... }`
- **Easy explanation:** Performs fib step in the SpadeScript runtime/language.


## Added Functions

### `add3`

- **Category:** Script Function
- **Syntax:** `define add3[a, b, c] { ... }`
- **Easy explanation:** Performs add3 in the SpadeScript runtime/language.


## Added Functions

### `show`

- **Category:** Script Function
- **Syntax:** `define show[self] { ... }`
- **Easy explanation:** Performs show in the SpadeScript runtime/language.


## Added Functions

### `kitty`

- **Category:** Script Function
- **Syntax:** `define kitty[a | subfunction: [] { ... }`
- **Easy explanation:** Performs kitty in the SpadeScript runtime/language.


## Added Functions

### `bubble_sort`

- **Category:** Script Function
- **Syntax:** `define bubble_sort[arr] { ... }`
- **Easy explanation:** Performs bubble sort in the SpadeScript runtime/language.

### `copy_list`

- **Category:** Script Function
- **Syntax:** `define copy_list[src] { ... }`
- **Easy explanation:** Performs copy list in the SpadeScript runtime/language.

### `insertion_sort`

- **Category:** Script Function
- **Syntax:** `define insertion_sort[arr] { ... }`
- **Easy explanation:** Performs insertion sort in the SpadeScript runtime/language.

### `merge_lists`

- **Category:** Script Function
- **Syntax:** `define merge_lists[left, right] { ... }`
- **Easy explanation:** Performs merge lists in the SpadeScript runtime/language.

### `merge_sort`

- **Category:** Script Function
- **Syntax:** `define merge_sort[arr] { ... }`
- **Easy explanation:** Performs merge sort in the SpadeScript runtime/language.

### `partition`

- **Category:** Script Function
- **Syntax:** `define partition[arr, lo, hi] { ... }`
- **Easy explanation:** Performs partition in the SpadeScript runtime/language.

### `quick_sort`

- **Category:** Script Function
- **Syntax:** `define quick_sort[arr] { ... }`
- **Easy explanation:** Performs quick sort in the SpadeScript runtime/language.

### `quick_sort_rec`

- **Category:** Script Function
- **Syntax:** `define quick_sort_rec[arr, lo, hi] { ... }`
- **Easy explanation:** Performs quick sort rec in the SpadeScript runtime/language.

### `selection_sort`

- **Category:** Script Function
- **Syntax:** `define selection_sort[arr] { ... }`
- **Easy explanation:** Performs selection sort in the SpadeScript runtime/language.

### `slice_list`

- **Category:** Script Function
- **Syntax:** `define slice_list[arr, lo, hi] { ... }`
- **Easy explanation:** Performs slice list in the SpadeScript runtime/language.


## Added Functions

### `join_csv`

- **Category:** Script Function
- **Syntax:** `define join_csv[arr] { ... }`
- **Easy explanation:** Performs join csv in the SpadeScript runtime/language.


## Added Functions

### `inner_fn`

- **Category:** Script Function
- **Syntax:** `define inner_fn[b] { ... }`
- **Easy explanation:** Performs inner fn in the SpadeScript runtime/language.

### `outer_fn`

- **Category:** Script Function
- **Syntax:** `define outer_fn[a] { ... }`
- **Easy explanation:** Performs outer fn in the SpadeScript runtime/language.


## Added Functions

### `mango`

- **Category:** Script Function
- **Syntax:** `define mango[] { ... }`
- **Easy explanation:** Performs mango in the SpadeScript runtime/language.


## Added Functions

### `add_via_helper`

- **Category:** Script Function
- **Syntax:** `define add_via_helper[a, b] { ... }`
- **Easy explanation:** Performs add via helper in the SpadeScript runtime/language.

### `is_even`

- **Category:** Script Function
- **Syntax:** `define is_even[n] { ... }`
- **Easy explanation:** Performs is even in the SpadeScript runtime/language.

### `is_odd`

- **Category:** Script Function
- **Syntax:** `define is_odd[n] { ... }`
- **Easy explanation:** Performs is odd in the SpadeScript runtime/language.

### `mul_one`

- **Category:** Script Function
- **Syntax:** `define mul_one[x] { ... }`
- **Easy explanation:** Performs mul one in the SpadeScript runtime/language.


## Added Functions

### `dbl`

- **Category:** Script Function
- **Syntax:** `define dbl[self] { ... }`
- **Easy explanation:** Performs dbl in the SpadeScript runtime/language.

### `if_inner`

- **Category:** Script Function
- **Syntax:** `define if_inner[] { ... }`
- **Easy explanation:** Performs if inner in the SpadeScript runtime/language.

### `make_msg`

- **Category:** Script Function
- **Syntax:** `define make_msg[x] { ... }`
- **Easy explanation:** Performs make msg in the SpadeScript runtime/language.

### `nested_bottom`

- **Category:** Script Function
- **Syntax:** `define nested_bottom[] { ... }`
- **Easy explanation:** Performs nested bottom in the SpadeScript runtime/language.


## Added Functions

### `bottom`

- **Category:** Script Function
- **Syntax:** `define bottom[] { ... }`
- **Easy explanation:** Performs bottom in the SpadeScript runtime/language.


## Added Functions

### `ack`

- **Category:** Script Function
- **Syntax:** `define ack[m, n] { ... }`
- **Easy explanation:** Performs ack in the SpadeScript runtime/language.

### `fib`

- **Category:** Script Function
- **Syntax:** `define fib[n] { ... }`
- **Easy explanation:** EXPECT: 65535

### `hanoi`

- **Category:** Script Function
- **Syntax:** `define hanoi[n] { ... }`
- **Easy explanation:** Performs hanoi in the SpadeScript runtime/language.


## Added Functions

### `collatz`

- **Category:** Script Function
- **Syntax:** `define collatz[start] { ... }`
- **Easy explanation:** EXPECT: 46

### `count_primes`

- **Category:** Script Function
- **Syntax:** `define count_primes[limit] { ... }`
- **Easy explanation:** Performs count primes in the SpadeScript runtime/language.

### `gcd`

- **Category:** Script Function
- **Syntax:** `define gcd[a, b] { ... }`
- **Easy explanation:** Performs gcd in the SpadeScript runtime/language.


## Added Functions

### `bump`

- **Category:** Script Function
- **Syntax:** `define bump[] { ... }`
- **Easy explanation:** Performs bump in the SpadeScript runtime/language.


## Added Functions

### `sumto`

- **Category:** Script Function
- **Syntax:** `define sumto[n] { ... }`
- **Easy explanation:** EXPECT: 12502500


## Added Functions

### `test_all`

- **Category:** Script Function
- **Syntax:** `define test_all[] { ... }`
- **Easy explanation:** Performs test all in the SpadeScript runtime/language.


## Added Functions

### `run_aot`

- **Category:** Script Function
- **Syntax:** `define run_aot[] { ... }`
- **Easy explanation:** Executes run aot during SpadeScript program evaluation.


## Added Functions

### `add`

- **Category:** Script Function
- **Syntax:** `define add[a, b] { ... }`
- **Easy explanation:** Performs add in the SpadeScript runtime/language.


## Added Functions

### `add_step`

- **Category:** Script Function
- **Syntax:** `define add_step[a, b] { ... }`
- **Easy explanation:** Performs add step in the SpadeScript runtime/language.


## Added Functions

### `get_val`

- **Category:** Script Function
- **Syntax:** `define get_val[self] { ... }`
- **Easy explanation:** Performs get val in the SpadeScript runtime/language.

### `step`

- **Category:** Script Function
- **Syntax:** `define step[self, d] { ... }`
- **Easy explanation:** Performs step in the SpadeScript runtime/language.


## Added Functions

### `f`

- **Category:** Script Function
- **Syntax:** `define f[arr] { ... }`
- **Easy explanation:** Performs f in the SpadeScript runtime/language.


## Added Functions

### `iabs`

- **Category:** Script Function
- **Syntax:** `define iabs[v] { ... }`
- **Easy explanation:** Performs iabs in the SpadeScript runtime/language.

### `imax`

- **Category:** Script Function
- **Syntax:** `define imax[a, b] { ... }`
- **Easy explanation:** Performs imax in the SpadeScript runtime/language.

### `make_sort_data`

- **Category:** Script Function
- **Syntax:** `define make_sort_data[n] { ... }`
- **Easy explanation:** --- 1. Sort suite (Lehmer RNG: exact in 53-bit float & 64-bit int) ---

### `qpart`

- **Category:** Script Function
- **Syntax:** `define qpart[arr, lo, hi] { ... }`
- **Easy explanation:** Performs qpart in the SpadeScript runtime/language.

### `qrec`

- **Category:** Script Function
- **Syntax:** `define qrec[arr, lo, hi] { ... }`
- **Easy explanation:** Performs qrec in the SpadeScript runtime/language.

### `sort_hash`

- **Category:** Script Function
- **Syntax:** `define sort_hash[arr] { ... }`
- **Easy explanation:** Performs sort hash in the SpadeScript runtime/language.

