"""Telegram videos through the command line: links, options, the anonymous download and its reuse."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import yt_dlp
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import HTTPError, TransportError

import billing
import core
import launcher
import media_input
import model_setup
import openai_api
import recording_pipeline
import scribe as app
from tests import apple_silicon


VIDEO = b"valid audio and video"


def video_player(post, *, link=True):
    """One video of an embedded post, as t.me writes it; without a link for a video that is too big."""
    file = f'<video src="https://cdn.example.test/{post}.mp4?token=abc"></video>' if link else "Media is too big"
    return (f'<a class="tgme_widget_message_video_player" href="https://t.me/{post}">{file}'
            '<time class="message_video_duration">0:33</time></a>')


def web_page(*videos, text="A talk: part 1/2"):
    body = f'<div class="tgme_widget_message_text">{text}</div>' if text else ""
    return "".join((*videos, body)).encode()


class TelegramCase(unittest.TestCase):
    """The real yt-dlp with its Telegram extractor runs; only its network access is replaced."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name).resolve() / "talks"
        self.page = web_page(video_player("Example_Talks/123"))
        self.file = VIDEO
        self.requests = requests = []
        test = self

        class WebServer(yt_dlp.YoutubeDL):
            def urlopen(self, req):
                url = req if isinstance(req, str) else req.url
                requests.append(url)
                answer = test.page if urlsplit(url).hostname == "t.me" else test.file
                if isinstance(answer, int):
                    raise HTTPError(Response(io.BytesIO(), url, {}, status=answer))
                if isinstance(answer, Exception):
                    raise answer
                return Response(io.BytesIO(answer), url, {"Content-Type": "text/html; charset=utf-8",
                                                          "Content-Length": str(len(answer))})

        def playable(path, duration=None):
            return path.is_file() and path.read_bytes() == VIDEO

        self.replace(patch.object(core, "load_env"), patch("yt_dlp.YoutubeDL", WebServer),
                     patch.object(media_input, "verify_video", side_effect=playable),
                     patch.object(media_input, "ffmpeg_executable", return_value="unused-ffmpeg"))

    def replace(self, *patches):
        for replaced in patches:
            replaced.start()
            self.addCleanup(replaced.stop)

    def run_scribe(self, *arguments):
        """The exit code, standard output and error message of one scribe.sh run."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = app.main(arguments)
            except SystemExit as exc:
                code = exc.code
            except core.AppError as exc:
                code = 2
                err.write(str(exc))
        return code, out.getvalue(), err.getvalue()

    def download(self, url="https://t.me/Example_Talks/123", *options):
        return self.run_scribe("--tg-video-download", url, "--output-dir", str(self.output), *options)

    def videos(self):
        return sorted(path.name for path in self.output.glob("*.*") if path.is_file())


class TelegramVideoTests(TelegramCase):
    """--tg-video-download: the video is saved and nothing processes it."""

    def setUp(self):
        super().setUp()
        # Saving a video must not reach any of these, nor need what they provide.
        self.replace(*(patch.object(owner, name, side_effect=AssertionError(f"{name} was called")) for owner, name in (
            (recording_pipeline, "process_files"), (recording_pipeline, "configure_mode"), (launcher, "native_open_reports"),
            (billing, "resolve"), (billing, "console_line"), (model_setup, "ensure_models"), (openai_api, "api_request"))))

    def test_small_public_video_is_saved_with_the_command_that_processes_it(self):
        code, out, err = self.download()
        self.assertEqual((code, err), (0, ""))
        saved = self.output / "A talk part 1 2 [example_talks-123].mp4"
        self.assertEqual(self.videos(), [saved.name])
        self.assertEqual(saved.read_bytes(), VIDEO)
        self.assertIn(str(saved), out)
        command = shlex.split(out.splitlines()[-1])
        self.assertEqual(command, [str(core.APP_DIR / "scribe.sh"), "-f", str(saved), "--output-dir", str(self.output)])
        self.assertFalse([path for path in (self.output / ".scribe-telegram").iterdir() if path.is_dir()])

    def test_repeated_run_reuses_the_file_also_after_a_rename(self):
        self.download()
        requests = len(self.requests)
        saved = self.output / self.videos()[0]
        renamed = saved.rename(self.output / "Better title [example_talks-123].mp4")
        # Another spelling of the channel, a topic and a query name the same post.
        for url in ("https://t.me/Example_Talks/123", "https://t.me/example_talks/7/123?single&thread=7"):
            with self.subTest(url=url):
                code, out, err = self.download(url)
                self.assertEqual((code, err), (0, ""))
                self.assertIn(shlex.quote(str(renamed)), out)
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(self.videos(), [renamed.name])

    def test_damaged_file_is_downloaded_again_and_never_overwritten(self):
        self.download()
        damaged = self.output / self.videos()[0]
        damaged.write_bytes(b"damaged")
        self.assertEqual(self.download()[0], 0)
        self.assertEqual(damaged.read_bytes(), b"damaged")
        self.assertEqual(self.videos(), ["A talk part 1 2 (2) [example_talks-123].mp4", damaged.name])

    def test_post_without_text_is_named_by_its_identity(self):
        self.page = web_page(video_player("Example_Talks/123"), text="")
        self.assertEqual(self.download()[0], 0)
        self.assertEqual(self.videos(), ["example_talks-123.mp4"])

    def test_link_to_one_post_of_an_album_downloads_only_its_video(self):
        self.page = web_page(video_player("Example_Talks/122"), video_player("Example_Talks/123"))
        self.assertEqual(self.download()[0], 0)
        self.assertEqual([url for url in self.requests if "cdn." in url],
                         ["https://cdn.example.test/Example_Talks/123.mp4?token=abc"])
        self.assertEqual(len(self.videos()), 1)

    def test_unreadable_video_is_never_published(self):
        self.file = b"no sound here"
        code, _, err = self.download()
        self.assertEqual(code, 2)
        self.assertIn("must contain readable video and audio in MKV, MP4 or WebM", err)
        self.assertEqual(self.videos(), [])
        self.assertFalse([path for path in (self.output / ".scribe-telegram").iterdir() if path.suffix != ".lock"])

    def test_video_the_web_page_does_not_offer_needs_a_sign_in(self):
        for name, page in (("too big", web_page(video_player("Example_Talks/123", link=False))),
                           ("no video", web_page())):
            with self.subTest(name):
                self.page = page
                code, _, err = self.download()
                self.assertEqual(code, 2)
                self.assertIn("public web page does not offer this video", err)
                self.assertIn("needs a Telegram sign-in, and this run has no terminal", err)
                self.assertEqual(self.videos(), [])

    def test_private_channel_needs_a_sign_in_and_is_not_requested_from_the_web(self):
        for url in ("https://t.me/c/1234567890/123", "https://t.me/c/1234567890/7/123"):
            with self.subTest(url=url):
                code, _, err = self.download(url)
                self.assertEqual(code, 2)
                self.assertIn("private channel", err)
                self.assertIn("needs a Telegram sign-in, and this run has no terminal", err)
        self.assertEqual(self.requests, [])

    def test_network_errors_are_reported_as_such_and_never_ask_for_a_sign_in(self):
        for page, file, expected in ((TransportError("Connection refused"), VIDEO, "connection to Telegram failed"),
                                     (None, TransportError("Connection reset by peer"), "connection to Telegram failed"),
                                     (429, VIDEO, "HTTP 429"), (None, 404, "HTTP 404"),
                                     (None, OSError(28, "No space left on device"), "Could not write")):
            with self.subTest(page=page, file=file):
                self.page = page or web_page(video_player("Example_Talks/123"))
                self.file = file
                code, _, err = self.download()
                self.assertEqual(code, 2)
                self.assertIn(expected, err)
                self.assertNotIn("sign-in", err)
                self.assertEqual(self.videos(), [])

    def test_every_accepted_form_of_link_names_one_post(self):
        for url in ("https://t.me/Example_Talks/123", "https://t.me/example_talks/123/", "https://T.me/Example_Talks/7/123",
                    "https://t.me/Example_Talks/123?single", "https://t.me/Example_Talks/123?thread=7&t=15"):
            with self.subTest(url=url):
                self.assertEqual(self.download(url)[0], 0)
        self.assertEqual(self.videos(), ["A talk part 1 2 [example_talks-123].mp4"])

    def test_rejected_links_say_what_is_wrong_and_how_to_copy_a_post_link(self):
        for url, expected in (
                ("https://t.me/+AbCdEf123456", "an invitation"),
                ("https://t.me/joinchat/AbCdEf123456", "an invitation"),
                ("https://t.me/Example_Talks", "names a channel without a post"),
                ("https://t.me/c/1234567890", "names a channel without a post"),
                ("tg://resolve?domain=Example_Talks&post=123", "tg:// links are not supported"),
                ("https://t.me/Example_Talks/123?comment=456", "in the comments under a post"),
                ("https://t.me/c/1234567890/7/123?thread=7&comment=456", "in the comments under a post"),
                *((url, "not the link of a Telegram post") for url in (
                    "", "123", "t.me/Example_Talks/123", "http://t.me/Example_Talks/123", "https://t.me/",
                    "https://example.test/Example_Talks/123", "https://t.me.example.test/Example_Talks/123",
                    "https://t.me@example.test/Example_Talks/123", "https://t.me/Example_Talks/zero",
                    "https://t.me/Example_Talks/0", "https://t.me/Example_Talks/1/2/3", "https://t.me/c/Example_Talks/123",
                    "https://t.me/../123", "https://t.me/Example_Talks/123 https://t.me/Example_Talks/124", "https://[t.me/a/1"))):
            with self.subTest(url=url):
                code, out, err = self.download(url)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(expected, err)
                self.assertIn("https://t.me/CHANNEL/123", err)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.output.exists())

    def test_every_other_option_is_an_error_that_names_it(self):
        url = "https://t.me/Example_Talks/123"
        for options, expected in (
                (["--judge"], "--judge"), (["--judge-model", "gpt-6.3-astra"], "--judge-model"),
                (["--transcription-model", "whisperx"], "--transcription-model"),  # the default value, still set by the user
                (["--diarization-model=nemotron"], "--diarization-model"), (["--summarize-model", "none"], "--summarize-model"),
                (["--report-tabs", "1", "5"], "--report-tabs"), (["--force", "--verify-models"], "--force, --verify-models"),
                (["--transcribe-only"], "--transcribe-only"), (["--summary-only"], "--summary-only"),
                (["--cookies", "cookies.txt"], "--cookies"), (["--cookies-from-browser", "brave"], "--cookies-from-browser"),
                (["--setup"], "--setup"), (["--show-prompt"], "--show-prompt"), (["--ui"], "--ui"),
                (["--offline"], "requires online mode"), (["--offline", "--judge"], "requires online mode"),
                (["-f", "talk.mp4"], "-f/--file"), (["--youtube", "https://youtu.be/FLoC0dhY4u4"], "--youtube"),
                (["--monitor-dir"], "--monitor-dir"), (["--tg-video-download", url], "exactly one")):
            with self.subTest(options=options):
                code, out, err = self.download(url, *options)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(expected, err.rpartition("error: ")[2])
        self.assertEqual(self.requests, [])
        self.assertFalse(self.output.exists())

    def test_defaults_from_env_are_no_options_of_the_run(self):
        settings = {"SCRIBE_SUMMARIZE_MODEL": "gpt-6.2-sol:low", "SCRIBE_REPORT_TABS": "1", "SCRIBE_JUDGE_MODEL": "gpt-6.3-astra",
                    "SCRIBE_BILLING": "none", "OPENAI_API_KEY": ""}
        with patch.dict(os.environ, settings):
            self.assertEqual(self.download()[0], 0)

    def test_videos_go_to_the_data_folder_by_default(self):
        with patch.object(Path, "cwd", return_value=self.output):
            self.assertEqual(self.run_scribe("--tg-video-download=https://t.me/Example_Talks/123")[0], 0)
        self.assertTrue((self.output / "data" / "A talk part 1 2 [example_talks-123].mp4").is_file())


class TelegramProcessingTests(TelegramCase):
    """--tg-video: the saved video goes through the pipeline, whose work on one recording is replaced."""

    def setUp(self):
        super().setUp()
        self.processed = []
        self.failure = None
        self.opened = []

        def process(source, args, auth, *, prepare_models):
            self.processed.append(args)
            if self.failure:
                raise self.failure
            for path in self.outputs(source, judge=args.judge):
                path.write_text("finished")

        self.replace(patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "SCRIBE_BILLING": "api-key"}),
                     patch.object(recording_pipeline, "process_file", side_effect=process),
                     patch.object(launcher, "native_open_reports", side_effect=lambda paths: self.opened.append(paths) or True))

    def outputs(self, source, *, judge=False):
        return [self.output / f"{source.stem}{suffix}" for suffix in
                (".log.md", ".summary.html", *([".judge.html"] if judge else []))]

    def process(self, *options, url="https://t.me/Example_Talks/123"):
        # The cloud recognizer needs neither this computer's platform nor local models.
        return self.run_scribe("--tg-video", url, "--output-dir", str(self.output),
                               "--transcription-model", "gpt-transcribe-online", *options)

    def test_video_is_processed_as_a_recording_and_its_report_opens(self):
        code, out, err = self.process()
        self.assertEqual((code, err), (0, ""))
        saved = self.output / "A talk part 1 2 [example_talks-123].mp4"
        self.assertEqual(saved.read_bytes(), VIDEO)
        self.assertEqual(len(self.processed), 1)
        self.assertEqual(self.opened, [[self.output / "A talk part 1 2 [example_talks-123].summary.html"]])

    def test_run_ends_with_the_paths_of_the_video_and_then_the_report(self):
        video = self.output / "A talk part 1 2 [example_talks-123].mp4"
        expected = [f"Video: {video}", f"Report: {self.outputs(video)[1]}"]
        self.assertEqual(self.process()[1].splitlines()[-2:], expected)
        self.assertEqual(self.process()[1].splitlines()[-2:], expected, "also when the report was ready before")

    def test_failed_run_ends_with_the_path_of_the_video_only(self):
        self.failure = core.AppError("recognition failed")
        out = self.process()[1]
        self.assertEqual(out.splitlines()[-1], f"Video: {self.output / self.videos()[0]}")
        self.assertNotIn("Report: ", out)

    def test_repeated_run_skips_the_complete_recording_and_opens_its_report(self):
        self.process()
        requests = len(self.requests)
        code, out, _ = self.process()
        self.assertEqual(code, 0)
        self.assertIn("Skipping", out)
        self.assertEqual((len(self.requests), len(self.processed)), (requests, 1))
        self.assertEqual(self.opened[1], self.opened[0])

    def test_video_saved_with_download_only_is_not_downloaded_again(self):
        self.download()
        requests = len(self.requests)
        saved = self.output / self.videos()[0]
        renamed = saved.rename(self.output / "Better title [example_talks-123].mp4")
        self.assertEqual(self.process()[0], 0)
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(self.opened, [[self.output / "Better title [example_talks-123].summary.html"]])
        self.assertTrue(renamed.is_file())
        # The other way round: a processed video is not downloaded again only to save it.
        self.assertEqual(self.download()[0], 0)
        self.assertEqual(len(self.requests), requests)

    def test_failed_processing_leaves_the_video_for_the_next_run(self):
        self.failure = core.AppError("recognition failed")
        code, out, _ = self.process()
        self.assertEqual(code, 1)
        self.assertIn("recognition failed", out)
        self.assertEqual(self.videos(), ["A talk part 1 2 [example_talks-123].mp4"])
        self.assertEqual(self.opened, [])
        requests = len(self.requests)
        self.failure = None
        self.assertEqual(self.process()[0], 0)
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(len(self.opened), 1)

    @apple_silicon()
    def test_judge_report_opens_beside_the_summary(self):
        self.assertEqual(self.process("--transcription-model", "whisperx", "--judge")[0], 0)
        stem = "A talk part 1 2 [example_talks-123]"
        self.assertEqual(self.opened, [[self.output / f"{stem}.summary.html", self.output / f"{stem}.judge.html"]])

    def test_processing_options_reach_the_pipeline(self):
        self.assertEqual(self.process("--transcribe-only", "--force", "--report-tabs", "1", "5")[0], 0)
        args = self.processed[0]
        self.assertEqual((args.summarize_model, args.force, args.report_tabs), (None, True, [1, 5]))

    def test_summary_only_uses_an_earlier_download_and_never_downloads(self):
        code, _, err = self.process("--summary-only")
        self.assertEqual(code, 2)
        self.assertIn("--summary-only needs a verified local Telegram download", err)
        self.assertEqual((self.requests, self.processed, self.videos()), ([], [], []))

        self.process()
        requests = len(self.requests)
        self.assertEqual(self.process("--summary-only")[0], 0)
        self.assertEqual((len(self.requests), len(self.processed)), (requests, 2))
        self.assertTrue(self.processed[1].summary_only)

    def test_video_that_needs_a_sign_in_is_not_processed(self):
        self.page = web_page(video_player("Example_Talks/123", link=False))
        code, _, err = self.process()
        self.assertEqual(code, 2)
        self.assertIn("needs a Telegram sign-in", err)
        self.assertEqual((self.processed, self.opened), ([], []))

    def test_invalid_links_and_options_fail_before_any_network_access(self):
        url = "https://t.me/Example_Talks/123"
        for options, expected in (
                (["--offline"], "requires online mode"), (["--offline", "--summary-only"], "requires online mode"),
                (["--tg-video", url], "--tg-video takes exactly one URL"),
                (["--setup"], "cannot be combined with --setup or --show-prompt"),
                (["--show-prompt"], "cannot be combined with --setup or --show-prompt"), (["--ui"], "no other option"),
                (["--cookies", "cookies.txt"], "require --youtube"), (["--cookies-from-browser", "brave"], "require --youtube"),
                (["--judge"], "--judge needs speaker-labelled turns"), (["--judge-model", "gpt-6.3-astra"], "requires --judge"),
                (["-f", "talk.mp4"], "-f/--file"), (["--youtube", "https://youtu.be/FLoC0dhY4u4"], "--youtube"),
                (["--monitor-dir"], "--monitor-dir"), (["--tg-video-download", url], "--tg-video-download")):
            with self.subTest(options=options):
                code, out, err = self.process(*options)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(expected, err.rpartition("error: ")[2])
        for url, expected in (("https://t.me/+AbCdEf123456", "an invitation"), ("https://t.me/Example_Talks", "without a post")):
            with self.subTest(url=url):
                code, _, err = self.process(url=url)
                self.assertEqual(code, 2)
                self.assertIn(expected, err)
        self.assertEqual((self.requests, self.processed), ([], []))
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
