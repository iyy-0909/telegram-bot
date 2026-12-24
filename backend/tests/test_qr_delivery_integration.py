import copy
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import bot_sender, cloner, handlers, media_policy


def task_view(task_id=1, *, enabled=True, chat=False):
    return SimpleNamespace(
        id=task_id,
        name=f"qr-task-{task_id}",
        account_id=1,
        bot_id=1,
        source_channel="@source",
        target_channels='["@target"]',
        filter_qr_code=enabled,
        filter_chat_screenshot=chat,
    )


def media_payload(files, caption="原始说明"):
    return {
        "ok": True,
        "type": "album" if len(files) > 1 else "single",
        "files": list(files),
        "text": caption,
        "_raw_text": caption,
        "_source_payload": SimpleNamespace(message=caption, entities=[]),
        "temp_dir": "test-downloads",
    }


class QrDeliveryIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def run_listener(self, prepared, tasks, *, before_queue=None, qr_files=None, during_scan=None,
                           process_result=None):
        sent_payloads = []

        def scan_files(_files):
            if during_scan:
                during_scan()
            return qr_files if qr_files is not None else ["qr.jpg"]

        async def network_send(_target, payload, **_kwargs):
            sent_payloads.append(copy.deepcopy(payload))
            return {"target_message_ids": [7]}

        async def queue(sender, *args, **kwargs):
            if before_queue:
                before_queue()
            return await sender(*args, **{
                key: kwargs[key]
                for key in ("task", "state", "prepared", "result", "raw_text")
            })

        with ExitStack() as stack:
            scan = stack.enter_context(patch.object(
                media_policy, "find_qr_code_files", side_effect=scan_files,
            ))
            process = stack.enter_context(patch.object(
                handlers, "process_content_async",
                AsyncMock(return_value=process_result or {"text": "改写说明", "blocked": False}),
            ))
            stack.enter_context(patch.object(
                handlers, "format_prepared_text",
                side_effect=lambda _source, text, **_kwargs: {"text": text, "plain_text": text},
            ))
            stack.enter_context(patch.object(handlers, "target_already_sent", return_value=False))
            stack.enter_context(patch.object(handlers, "update_listener_status"))
            mark = stack.enter_context(patch.object(handlers, "mark_listener_message_sent"))
            events = stack.enter_context(patch.object(handlers, "add_listener_send_event"))
            stack.enter_context(patch.object(handlers.send_queue, "send", side_effect=queue))
            network = stack.enter_context(patch.object(handlers, "send_prepared_by_bot", side_effect=network_send))
            result = await handlers.send_prepared_to_tasks(prepared, tasks, 10, grouped_id=20)

        return SimpleNamespace(result=result, payloads=sent_payloads, scan=scan,
                               process=process, mark=mark, events=events, network=network)

    async def run_clone(self, prepared, task, *, before_queue=None, qr_files=None, during_scan=None,
                        from_history=False):
        sent_payloads = []

        def scan_files(_files):
            if during_scan:
                during_scan()
            return qr_files if qr_files is not None else ["qr.jpg"]

        async def network_send(_target, payload, **_kwargs):
            sent_payloads.append(copy.deepcopy(payload))
            return {"target_message_ids": [8]}

        async def queue(sender, *args, **kwargs):
            if before_queue:
                before_queue()
            return await sender(*args, **{
                key: kwargs[key]
                for key in ("task", "state", "source_payload", "text", "raw_text")
            })

        with ExitStack() as stack:
            scan = stack.enter_context(patch.object(
                media_policy, "find_qr_code_files", side_effect=scan_files,
            ))
            stack.enter_context(patch.object(cloner, "delivered_targets", return_value=set()))
            stack.enter_context(patch.object(cloner, "update_my_channel_clone_status", return_value=0))
            stack.enter_context(patch.object(cloner, "is_album_sent", return_value=False))
            stack.enter_context(patch.object(cloner, "is_message_sent", return_value=False))
            stack.enter_context(patch.object(cloner, "prepare_album", AsyncMock(return_value=prepared)))
            stack.enter_context(patch.object(cloner, "prepare_single_message", AsyncMock(return_value=prepared)))
            stack.enter_context(patch.object(
                cloner, "format_prepared_text",
                side_effect=lambda _source, text, **_kwargs: {"text": text, "plain_text": text},
            ))
            mark = stack.enter_context(patch.object(cloner, "mark_message_sent"))
            events = stack.enter_context(patch.object(cloner, "add_clone_send_event"))
            cleanup = stack.enter_context(patch.object(cloner, "cleanup_prepared"))
            stack.enter_context(patch.object(cloner.send_queue, "send", side_effect=queue))
            network = stack.enter_context(patch.object(cloner, "send_prepared_by_bot", side_effect=network_send))
            if from_history:
                async def messages(*_args, **_kwargs):
                    for mid in (9, 10):
                        yield SimpleNamespace(id=mid, grouped_id=20, message=prepared["_raw_text"])

                task.last_message_id = 0
                task.single_delay = task.target_delay = 1
                task.remove_contact_lines = False
                client = SimpleNamespace(iter_messages=messages)
                stack.enter_context(patch.object(cloner.account_manager, "get_client", return_value=client))
                stack.enter_context(patch.object(cloner, "notify_task_event"))
                stack.enter_context(patch.object(cloner, "notify_error"))
                stack.enter_context(patch.object(cloner, "update_clone_task"))
                progress = stack.enter_context(patch.object(cloner, "update_clone_progress"))
                stack.enter_context(patch.object(cloner, "enter_listener_after_clone", return_value={}))
                result = await cloner.clone_task(task)
                progress.assert_called_once_with(task.id, 10)
            else:
                album = prepared["type"] == "album"
                result = await cloner.send_to_targets(
                    None, task, ["@target"], 10, 20 if album else None, prepared["type"],
                    [] if album else prepared["_source_payload"],
                    {"text": "改写说明" if prepared["text"] else "", "_runtime_raw_text": prepared["_raw_text"]},
                    delay=0,
                )

        return SimpleNamespace(result=result, payloads=sent_payloads, scan=scan,
                               mark=mark, events=events, cleanup=cleanup, network=network)

    async def test_share_video_variant_preserve_caption_and_other_media(self):
        source = media_payload(["qr.jpg", "a.mp4", "b.png"])
        tasks = [task_view(i) for i in range(1, 4)]
        for task in tasks[:2]:
            task.video_watermark = {"enabled": True}
        with patch("bot.video_policy.transform", return_value=1) as worker:
            out = await self.run_listener(source, tasks)
        worker.assert_awaited_once()
        output = str(worker.call_args.args[1])
        self.assertEqual(source["files"], ["qr.jpg", "a.mp4", "b.png"])
        self.assertEqual([p["files"] for p in out.payloads], [
            [output, "b.png"], [output, "b.png"], ["a.mp4", "b.png"],
        ])
        self.assertIn("视频已处理", out.payloads[0]["_media_filter_message"])
        self.assertIn("二维码", out.payloads[0]["_media_filter_message"])
        self.assertEqual(out.payloads[0]["text"], "改写说明")

    async def test_video_settings_changed_in_queue_only_transcode_outside_lock(self):
        active = False
        async def transform(*args):
            self.assertFalse(active)
            return 2
        for runner in (self.run_listener, self.run_clone):
            task = task_view(enabled=False)
            def enable():
                task.video_watermark = {"enabled": True}
            async def guard(queue, *args, **kwargs):
                nonlocal active
                from bot.video_policy import send_with_video_refresh
                async def checked(*a, **kw):
                    nonlocal active
                    active = True
                    try:
                        return await queue.send(*a, **kw)
                    finally:
                        active = False
                return await send_with_video_refresh(SimpleNamespace(send=checked), *args, **kwargs)

            module = handlers if runner == self.run_listener else cloner
            arg = [task] if module is handlers else task
            with (patch("bot.video_policy.transform", side_effect=transform) as worker,
                  patch.object(module, "send_with_video_refresh", new=guard)):
                out = await runner(media_payload(["clip.mp4"]), arg, before_queue=enable)
                out.network.assert_awaited_once()
                self.assertEqual(out.payloads[0]["files"], [str(worker.call_args.args[1])])
                self.assertEqual(out.payloads[0]["text"], "改写说明")
                restored = await runner(media_payload(["clip.mp4"]), arg,
                                        before_queue=lambda: setattr(task, "video_watermark", None))
                self.assertEqual(restored.payloads[0]["files"], ["clip.mp4"])
                self.assertEqual(worker.await_count, 2)

    async def test_captionless_video_and_failures_keep_independent_filters(self):
        task = task_view(enabled=False)
        task.video_watermark = {"enabled": True}
        with patch("bot.video_policy.transform", return_value=0):
            solo = await self.run_listener(media_payload(["clip.mov"], ""), [task],
                process_result={"blocked": True, "reason": "empty_after_process"})
            self.assertEqual(solo.payloads[0]["files"], ["clip.mov"])
            album = await self.run_clone(media_payload(["clip.mov", "image.jpg"], ""), task, from_history=True)
            self.assertEqual(album.payloads[0]["files"], ["clip.mov", "image.jpg"])
            rejected = await self.run_listener(media_payload(["clip.mov"], ""), [task],
                process_result={"blocked": True, "reason": "required_keyword_missing"})
            rejected.network.assert_not_awaited()
        with patch("bot.video_policy.transform", side_effect=RuntimeError("hidden")):
            skipped = await self.run_listener(media_payload(["clip.mp4"], ""), [task])
            skipped.network.assert_not_awaited()
            self.assertIn("跳过视频", skipped.events.call_args.kwargs["message"])
            mixed = await self.run_clone(media_payload(["clip.mp4", "keep.jpg"]), task)
            self.assertEqual(mixed.payloads[0]["files"], ["keep.jpg"])
            self.assertEqual(mixed.payloads[0]["type"], "single")
            self.assertNotIn("hidden", mixed.payloads[0]["_media_filter_message"])
            task.video_watermark["failure"] = "original"
            fallback = await self.run_clone(media_payload(["clip.mp4"]), task)
            self.assertEqual(fallback.payloads[0]["files"], ["clip.mp4"])

    async def test_four_independent_policies_for_one_download(self):
        files = ["qr.jpg", "chat.jpg", "both.jpg", "photo.png", "video.mp4"]
        prepared = media_payload(files)
        tasks = [task_view(1, enabled=False, chat=True), task_view(2),
                 task_view(3, chat=True), task_view(4, enabled=False)]
        with patch.object(media_policy, "find_chat_screenshot_files", return_value=files[1:3]) as scan:
            outcome = await self.run_listener(prepared, tasks, qr_files=[files[0], files[2]])
        scan.assert_called_once_with(files)
        outcome.scan.assert_called_once_with(files)
        self.assertEqual(prepared["files"], files)
        self.assertEqual([p["files"] for p in outcome.payloads], [
            [files[0], *files[3:]], [files[1], *files[3:]], files[3:], files,
        ])
        self.assertEqual(outcome.payloads[2]["_media_removed_files"], files[:3])
        self.assertIn("1 张含二维码的聊天记录图片", outcome.payloads[2]["_media_filter_message"])
        self.assertNotIn("二维码", outcome.payloads[0]["_media_filter_message"])

    async def test_chat_alone_skips_empty_or_sends_processed_caption(self):
        task = task_view(enabled=False, chat=True)
        with patch.object(media_policy, "find_chat_screenshot_files", return_value=["chat.png"]):
            filtered = await self.run_listener(media_payload(["chat.png"], ""), [task])
            clone = await self.run_clone(media_payload(["chat.png"]), task)
            history = await self.run_clone(media_payload(["chat.png", "video.mp4"], ""), task, from_history=True)
        filtered.scan.assert_not_called()
        filtered.process.assert_not_awaited()
        filtered.network.assert_not_awaited()
        self.assertIn("聊天记录图片", filtered.events.call_args.kwargs["message"])
        self.assertEqual(clone.payloads[0]["type"], "text")
        self.assertEqual(clone.payloads[0]["text"], "改写说明")
        self.assertEqual(history.payloads[0]["files"], ["video.mp4"])
        self.assertEqual(history.payloads[0]["type"], "single")

    async def test_queue_rechecks_chat_switch_without_restoring_old_text(self):
        task = task_view(enabled=False)
        with patch.object(media_policy, "find_chat_screenshot_files", return_value=["chat.jpg"]) as scan:
            result = await self.run_listener(media_payload(["chat.jpg"]), [task],
                before_queue=lambda: setattr(task, "filter_chat_screenshot", True))
            restored = await self.run_clone(media_payload(["chat.jpg"]), task,
                before_queue=lambda: setattr(task, "filter_chat_screenshot", False))
            disabled = await self.run_listener(media_payload(["chat.jpg"]), [task])
        self.assertEqual(scan.call_count, 2)
        self.assertEqual(result.payloads[0]["files"], [])
        self.assertEqual(restored.payloads[0]["files"], ["chat.jpg"])
        self.assertEqual(disabled.payloads[0]["files"], ["chat.jpg"])
        for outcome in (result, restored, disabled):
            self.assertEqual(outcome.payloads[0]["text"], "改写说明")

    async def test_switching_filters_during_scan_only_applies_latest_policy(self):
        task = task_view()
        def switch():
            task.filter_qr_code = False
            task.filter_chat_screenshot = True
        with patch.object(media_policy, "find_chat_screenshot_files", return_value=["chat.jpg"]) as scan:
            outcome = await self.run_clone(media_payload(["qr.jpg", "chat.jpg"]), task, during_scan=switch)
        self.assertEqual(outcome.payloads[0]["files"], ["qr.jpg"])
        scan.assert_called_once()

    async def test_listener_mixed_album_preserves_shared_media_for_disabled_task(self):
        original = ["qr.jpg", "photo.jpg", "video.mp4"]
        prepared = media_payload(original)
        outcome = await self.run_listener(prepared, [task_view(), task_view(2, enabled=False)])
        self.assertTrue(outcome.result)
        self.assertEqual(len(outcome.payloads), 2)
        self.assertEqual(outcome.payloads[0]["files"], original[1:])
        self.assertEqual(outcome.payloads[0]["type"], "album")
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")
        self.assertEqual(outcome.payloads[1]["files"], original)
        self.assertEqual(prepared["files"], original)
        outcome.scan.assert_called_once_with(original)

    async def test_listener_qr_caption_is_sent_as_text(self):
        outcome = await self.run_listener(media_payload(["qr.jpg"]), [task_view()])
        self.assertEqual(outcome.payloads[0]["files"], [])
        self.assertEqual(outcome.payloads[0]["type"], "text")
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")
        outcome.mark.assert_called_once()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "success")

    async def test_all_qr_formatted_caption_uses_text_endpoint(self):
        result = {"text": "<b>保留文字</b>", "parse_mode": "HTML", "blocked": False}
        outcome = await self.run_listener(
            media_payload(["qr.jpg", "qr2.jpg"]), [task_view()],
            qr_files=["qr.jpg", "qr2.jpg"], process_result=result,
        )
        with (
            patch.object(bot_sender, "bot_send_text") as send_text,
            patch.object(bot_sender, "bot_send_single_file") as send_file,
            patch.object(bot_sender, "bot_send_album") as send_album,
        ):
            await bot_sender.bot_send_prepared("test", "@target", outcome.payloads[0])
        send_text.assert_awaited_once()
        self.assertEqual(send_text.await_args.kwargs["text"], result["text"])
        self.assertEqual(send_text.await_args.kwargs["parse_mode"], "HTML")
        send_file.assert_not_awaited()
        send_album.assert_not_awaited()

    async def test_all_qr_skip_if_final_formatting_empties_caption(self):
        outcome = await self.run_listener(
            media_payload(["qr.jpg"]), [task_view()],
            process_result={"text": "", "blocked": False},
        )
        outcome.network.assert_not_awaited()
        outcome.mark.assert_not_called()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_listener_qr_only_without_caption_skips_ai_and_network(self):
        outcome = await self.run_listener(media_payload(["qr.jpg"], ""), [task_view()])
        self.assertEqual(outcome.result, 0)
        outcome.process.assert_not_awaited()
        outcome.network.assert_not_awaited()
        outcome.mark.assert_not_called()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_listener_two_media_keep_photo_and_caption(self):
        outcome = await self.run_listener(media_payload(["qr.jpg", "photo.jpg"]), [task_view()])
        self.assertEqual(outcome.payloads[0]["files"], ["photo.jpg"])
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")

    async def test_listener_captionless_mixed_album_preserves_media_but_not_keyword_rejections(self):
        prepared = media_payload(["qr.jpg", "video.mp4"], "")
        outcome = await self.run_listener(prepared, [task_view()],
            process_result={"blocked": True, "reason": "empty_after_process", "text": ""})
        self.assertEqual(outcome.payloads[0]["files"], ["video.mp4"])
        self.assertEqual(outcome.payloads[0]["text"], "")
        outcome = await self.run_listener(prepared, [task_view()],
            process_result={"blocked": True, "reason": "required_keyword_missing", "text": ""})
        outcome.network.assert_not_awaited()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_listener_album_downgrades_to_single_remaining_video(self):
        outcome = await self.run_listener(
            media_payload(["qr.jpg", "qr2.jpg", "video.mp4"]), [task_view()],
            qr_files=["qr.jpg", "qr2.jpg"],
        )
        self.assertEqual(outcome.payloads[0]["files"], ["video.mp4"])
        self.assertEqual(outcome.payloads[0]["type"], "single")
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")

    async def test_listener_queue_enable_keeps_caption(self):
        task = task_view(enabled=False)
        outcome = await self.run_listener(
            media_payload(["qr.jpg"]), [task],
            before_queue=lambda: setattr(task, "filter_qr_code", True),
        )
        self.assertEqual(outcome.payloads[0]["files"], [])
        self.assertEqual(outcome.payloads[0]["text"], "原始说明")
        outcome.mark.assert_called_once()
        self.assertEqual([c.kwargs["event_type"] for c in outcome.events.call_args_list],
                         ["sending", "success"])
        outcome.scan.assert_called_once()

    async def test_listener_queue_disable_restores_original_media_and_caption(self):
        task = task_view()
        original = ["qr.jpg", "photo.jpg", "video.mp4"]
        outcome = await self.run_listener(
            media_payload(original), [task],
            before_queue=lambda: setattr(task, "filter_qr_code", False),
        )
        self.assertEqual(outcome.payloads[0]["files"], original)
        self.assertEqual(outcome.payloads[0]["text"], "原始说明")
        self.assertFalse(outcome.payloads[0]["_media_removed_files"])

    async def test_clone_mixed_album_removes_qr_and_cleans_all_original_files(self):
        original = ["qr.jpg", "qr2.jpg", "video.mp4"]
        prepared = media_payload(original)
        outcome = await self.run_clone(prepared, task_view(), qr_files=original[:2])
        self.assertTrue(outcome.result)
        self.assertEqual(outcome.payloads[0]["files"], ["video.mp4"])
        self.assertEqual(outcome.payloads[0]["type"], "single")
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")
        self.assertEqual(prepared["files"], original)
        outcome.cleanup.assert_called_once_with(prepared)
        self.assertEqual(outcome.cleanup.call_args.args[0]["files"], original)
        self.assertEqual(outcome.mark.call_args.kwargs["grouped_id"], 20)

    async def test_clone_single_qr_caption_is_recorded_as_text(self):
        prepared = media_payload(["qr.jpg"])
        outcome = await self.run_clone(prepared, task_view())
        self.assertEqual(outcome.payloads[0]["files"], [])
        self.assertEqual(outcome.payloads[0]["text"], "改写说明")
        event = outcome.events.call_args.kwargs
        self.assertEqual(event["event_type"], "success")
        self.assertEqual(event["message_type"], "text")
        self.assertEqual(event["text"], "改写说明")
        self.assertEqual(event["caption"], "")
        outcome.cleanup.assert_called_once_with(prepared)

    async def test_clone_history_keeps_only_non_qr_media_without_caption(self):
        prepared = media_payload(["qr.jpg", "photo.jpg"], "")
        outcome = await self.run_clone(prepared, task_view(), from_history=True)
        self.assertEqual(outcome.payloads[0]["files"], ["photo.jpg"])
        self.assertEqual(outcome.payloads[0]["text"], "")
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "success")

    async def test_clone_history_no_qr_preserves_original_empty_text_filter(self):
        prepared = media_payload(["normal.jpg", "photo.jpg"], "")
        outcome = await self.run_clone(prepared, task_view(), from_history=True, qr_files=[])
        outcome.network.assert_not_awaited()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_clone_history_still_applies_keyword_rules_before_download(self):
        task = task_view()
        task.blocked_keywords = '["广告"]'
        prepared = media_payload(["qr.jpg", "photo.jpg"], "广告")
        outcome = await self.run_clone(prepared, task, from_history=True)
        outcome.scan.assert_not_called()
        outcome.network.assert_not_awaited()
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_clone_all_qr_no_caption_is_filtered_and_deduped(self):
        prepared = media_payload(["qr.jpg", "qr2.jpg"], "")
        outcome = await self.run_clone(prepared, task_view(), qr_files=prepared["files"])
        self.assertEqual(outcome.result, "filtered")
        outcome.network.assert_not_awaited()
        outcome.mark.assert_called_once()
        outcome.cleanup.assert_called_once_with(prepared)
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "filtered")

    async def test_clone_queue_enable_detects_and_filters_with_no_false_success(self):
        task = task_view(enabled=False)
        prepared = media_payload(["qr.jpg"], "")
        outcome = await self.run_clone(
            prepared, task, before_queue=lambda: setattr(task, "filter_qr_code", True),
        )
        self.assertEqual(outcome.result, "filtered")
        outcome.network.assert_not_awaited()
        outcome.scan.assert_called_once_with(["qr.jpg"])
        self.assertEqual([c.kwargs["event_type"] for c in outcome.events.call_args_list], ["filtered"])
        outcome.mark.assert_called_once()
        outcome.cleanup.assert_called_once_with(prepared)

    async def test_clone_queue_disable_restores_original_media(self):
        task = task_view()
        original = ["qr.jpg", "photo.jpg", "video.mp4"]
        outcome = await self.run_clone(
            media_payload(original), task,
            before_queue=lambda: setattr(task, "filter_qr_code", False),
        )
        self.assertTrue(outcome.result)
        self.assertEqual(outcome.payloads[0]["files"], original)
        self.assertEqual(outcome.payloads[0]["text"], "原始说明")
        self.assertFalse(outcome.payloads[0]["_media_removed_files"])

    async def test_listener_disable_during_scan_does_not_filter_stale_task_policy(self):
        task = task_view()
        outcome = await self.run_listener(
            media_payload(["qr.jpg"]), [task],
            during_scan=lambda: setattr(task, "filter_qr_code", False),
        )
        self.assertTrue(outcome.result)
        self.assertEqual(outcome.payloads[0]["files"], ["qr.jpg"])
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "success")

    async def test_clone_disable_during_scan_does_not_filter_stale_task_policy(self):
        task = task_view()
        outcome = await self.run_clone(
            media_payload(["qr.jpg"]), task,
            during_scan=lambda: setattr(task, "filter_qr_code", False),
        )
        self.assertTrue(outcome.result)
        self.assertEqual(outcome.payloads[0]["files"], ["qr.jpg"])
        self.assertEqual(outcome.events.call_args.kwargs["event_type"], "success")


if __name__ == "__main__":
    unittest.main()
