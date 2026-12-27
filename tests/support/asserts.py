"""这些断言忽略 _TUNING_KWARGS。验证等待时长时直接检查 call.kwargs。"""

_TUNING_KWARGS = frozenset({
    "after_sleep",
    "time_out",
    "wait_confirm",
    "settle_time",
    "check_interval",
    "duration",
})


def _semantic_kwargs(kwargs):
    return {key: value for key, value in kwargs.items() if key not in _TUNING_KWARGS}


def _format(call_args_list):
    return "\n".join(f"  {call}" for call in call_args_list) or "  <无调用>"


def _matches(call, args, kwargs):
    expected = _semantic_kwargs(kwargs)
    return call.args == args and all(call.kwargs.get(key) == value for key, value in expected.items())


def matching_calls(mock, *args, **kwargs):
    return [call for call in mock.call_args_list if _matches(call, args, kwargs)]


def assert_called_once_semantic(mock, *args, **kwargs):
    calls = mock.call_args_list
    if len(calls) != 1:
        raise AssertionError(f"期望恰好 1 次调用，实际 {len(calls)} 次：\n{_format(calls)}")
    if not _matches(calls[0], args, kwargs):
        raise AssertionError(f"调用不匹配：目标 args={args}，语义 kwargs={_semantic_kwargs(kwargs)}"
                             f"\n实际调用：\n{_format(calls)}")


def assert_last_call_semantic(mock, *args, **kwargs):
    calls = mock.call_args_list
    if not calls:
        raise AssertionError("尚无调用，无法断言最后一次调用")
    if not _matches(calls[-1], args, kwargs):
        raise AssertionError(f"末次调用不匹配：目标 args={args}，语义 kwargs={_semantic_kwargs(kwargs)}"
                             f"\n实际调用：\n{_format(calls)}")


def assert_any_call_semantic(mock, *args, **kwargs):
    if not matching_calls(mock, *args, **kwargs):
        raise AssertionError(f"未找到匹配调用：目标 args={args}，语义 kwargs={_semantic_kwargs(kwargs)}"
                             f"\n实际调用：\n{_format(mock.call_args_list)}")
