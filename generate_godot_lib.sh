#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"

cat << 'EOF' > SpadeScriptGodotLib.cs
using System;
using Godot;
using SpadeScriptNative;

namespace SpadeScriptGodot
{
    public enum SimStepMode
    {
        Linear = 0,
        Decay = 1,
        Wave = 2
    }

    public sealed partial class SpadeScriptGodotLib : Node
    {
        [Export]
        public int EntityCount { get; set; } = 256;

        [Export]
        public SimStepMode InitialMode { get; set; } = SimStepMode.Linear;

        [Export]
        public double InitialParam { get; set; } = 1.0;

        [Export]
        public bool AutoStepInPhysics { get; set; } = true;

        private SpadeScriptNativeBridge? _bridge;
        private double[] _stateBuffer = Array.Empty<double>();

        public ulong TickCount => _bridge?.TickCount ?? 0UL;
        public double TotalTime => _bridge?.TotalTime ?? 0.0;
        public string LastError => _bridge?.LastError ?? string.Empty;
        public string LastOutput => _bridge?.LastOutput ?? string.Empty;
        public ReadOnlySpan<double> StateSpan => _stateBuffer;

        public override void _Ready()
        {
            _bridge = new SpadeScriptNativeBridge(ProjectSettings.GlobalizePath("res://"));
            ResizeEntities(Math.Max(1, EntityCount));
            SetMode(InitialMode, InitialParam);
        }

        public override void _PhysicsProcess(double delta)
        {
            if (!AutoStepInPhysics || _bridge == null || _stateBuffer.Length == 0)
            {
                return;
            }

            int rc = _bridge.StepF64Buffer(delta, _stateBuffer);
            if (rc != 0)
            {
                GD.PushError($"SpadeScript StepF64Buffer failed (rc={rc}): {_bridge.LastError}");
            }
        }

        public void ResizeEntities(int count)
        {
            EntityCount = Math.Max(1, count);
            _stateBuffer = new double[EntityCount];
        }

        public void FillState(double value)
        {
            Array.Fill(_stateBuffer, value);
        }

        public double GetValue(int index)
        {
            return (index >= 0 && index < _stateBuffer.Length) ? _stateBuffer[index] : 0.0;
        }

        public void SetValue(int index, double value)
        {
            if (index >= 0 && index < _stateBuffer.Length)
            {
                _stateBuffer[index] = value;
            }
        }

        public void SetMode(SimStepMode mode, double param)
        {
            if (_bridge == null) return;
            _bridge.SetStepMode((int)mode);
            _bridge.SetStepParam(param);
        }

        public bool EvalScript(string code)
        {
            if (_bridge == null) return false;
            int rc = _bridge.EvalCaptured(code);
            if (rc != 0)
            {
                GD.PushError($"SpadeScript EvalScript failed: {_bridge.LastError}");
                return false;
            }
            return true;
        }

        public bool LoadAndRunSource(string source)
        {
            if (_bridge == null) return false;
            if (_bridge.LoadSource(source) != 0)
            {
                GD.PushError($"SpadeScript LoadSource failed: {_bridge.LastError}");
                return false;
            }
            if (_bridge.RunLoaded() != 0)
            {
                GD.PushError($"SpadeScript RunLoaded failed: {_bridge.LastError}");
                return false;
            }
            return true;
        }

        public string? CompileToC(string source)
        {
            return _bridge?.EmitC(source);
        }

        public override void _ExitTree()
        {
            _bridge?.Dispose();
            _bridge = null;
        }
    }
}
EOF

ls -la SpadeScriptGodotLib.cs
