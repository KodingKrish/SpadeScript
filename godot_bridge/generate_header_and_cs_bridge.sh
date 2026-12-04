#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"
export PATH="$HOME/.cargo/bin:$PATH"

cat << 'EOF' > spadescript.h
#ifndef SPADESCRIPT_H
#define SPADESCRIPT_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct SsHandle SsHandle;

SsHandle *ss_create(void);
void ss_destroy(SsHandle *handle);

const char *ss_last_error(const SsHandle *handle);
const char *ss_last_output(const SsHandle *handle);

int ss_set_base_dir(SsHandle *handle, const char *dir);
int ss_load_source(SsHandle *handle, const char *src);
int ss_load_ssbc(SsHandle *handle, const uint8_t *bytes, size_t len);
int ss_run_loaded(SsHandle *handle);
int ss_eval_captured(SsHandle *handle, const char *src);

char *ss_emit_c_alloc(SsHandle *handle, const char *src);
void ss_free_c_string(char *s);

int ss_set_step_mode(SsHandle *handle, int mode);
int ss_set_step_param(SsHandle *handle, double param);
int ss_step_f64_buffer(SsHandle *handle, double dt, double *buf, size_t len);

uint64_t ss_tick_count(const SsHandle *handle);
double ss_total_time(const SsHandle *handle);

#ifdef __cplusplus
}
#endif

#endif /* SPADESCRIPT_H */
EOF

cat << 'EOF' > SpadeScriptNativeBridge.cs
using System;
using System.Runtime.InteropServices;

namespace SpadeScriptNative
{
    public sealed class SpadeScriptNativeBridge : IDisposable
    {
        private const string NativeLib = "spadescript";

        private static class Native
        {
            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_create")]
            internal static extern IntPtr Create();

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_destroy")]
            internal static extern void Destroy(IntPtr handle);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_last_error")]
            internal static extern IntPtr LastError(IntPtr handle);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_last_output")]
            internal static extern IntPtr LastOutput(IntPtr handle);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_set_base_dir")]
            internal static extern int SetBaseDir(IntPtr handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string? dir);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_load_source")]
            internal static extern int LoadSource(IntPtr handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string src);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_load_ssbc")]
            internal static extern int LoadSsbc(IntPtr handle, byte[] bytes, nuint len);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_run_loaded")]
            internal static extern int RunLoaded(IntPtr handle);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_eval_captured")]
            internal static extern int EvalCaptured(IntPtr handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string src);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_emit_c_alloc")]
            internal static extern IntPtr EmitCAlloc(IntPtr handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string src);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_free_c_string")]
            internal static extern void FreeCString(IntPtr ptr);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_set_step_mode")]
            internal static extern int SetStepMode(IntPtr handle, int mode);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_set_step_param")]
            internal static extern int SetStepParam(IntPtr handle, double param);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_step_f64_buffer")]
            internal static extern int StepF64Buffer(IntPtr handle, double dt, [In, Out] double[] buf, nuint len);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_tick_count")]
            internal static extern ulong TickCount(IntPtr handle);

            [DllImport(NativeLib, CallingConvention = CallingConvention.Cdecl, EntryPoint = "ss_total_time")]
            internal static extern double TotalTime(IntPtr handle);
        }

        private IntPtr _handle;
        private bool _disposed;

        public SpadeScriptNativeBridge(string? baseDir = null)
        {
            _handle = Native.Create();
            if (_handle == IntPtr.Zero)
            {
                throw new InvalidOperationException("ss_create returned null");
            }
            if (!string.IsNullOrEmpty(baseDir))
            {
                SetBaseDir(baseDir);
            }
        }

        public string LastError =>
            _handle == IntPtr.Zero ? string.Empty : (Marshal.PtrToStringUTF8(Native.LastError(_handle)) ?? string.Empty);

        public string LastOutput =>
            _handle == IntPtr.Zero ? string.Empty : (Marshal.PtrToStringUTF8(Native.LastOutput(_handle)) ?? string.Empty);

        public ulong TickCount => _handle == IntPtr.Zero ? 0UL : Native.TickCount(_handle);
        public double TotalTime => _handle == IntPtr.Zero ? 0.0 : Native.TotalTime(_handle);

        public int SetBaseDir(string? dir) => Native.SetBaseDir(_handle, dir);
        public int LoadSource(string src) => Native.LoadSource(_handle, src);
        public int LoadSsbc(byte[] bytes) => Native.LoadSsbc(_handle, bytes, (nuint)bytes.Length);
        public int RunLoaded() => Native.RunLoaded(_handle);
        public int EvalCaptured(string src) => Native.EvalCaptured(_handle, src);
        public int SetStepMode(int mode) => Native.SetStepMode(_handle, mode);
        public int SetStepParam(double param) => Native.SetStepParam(_handle, param);

        public int StepF64Buffer(double dt, double[] buffer)
        {
            if (buffer == null) throw new ArgumentNullException(nameof(buffer));
            if (buffer.Length == 0) return 0;
            return Native.StepF64Buffer(_handle, dt, buffer, (nuint)buffer.Length);
        }

        public string? EmitC(string src)
        {
            IntPtr ptr = Native.EmitCAlloc(_handle, src);
            if (ptr == IntPtr.Zero) return null;
            try
            {
                return Marshal.PtrToStringUTF8(ptr);
            }
            finally
            {
                Native.FreeCString(ptr);
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            if (_handle != IntPtr.Zero)
            {
                Native.Destroy(_handle);
                _handle = IntPtr.Zero;
            }
            GC.SuppressFinalize(this);
        }

        ~SpadeScriptNativeBridge()
        {
            Dispose();
        }
    }
}
EOF

ls -la spadescript.h SpadeScriptNativeBridge.cs
