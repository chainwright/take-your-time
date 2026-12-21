# How long the line waits before it answers (recorded test calls, 20.12.2026)

Three test calls through the real phone network at 10:13, 10:15 and 10:20 CST, two legs each (0, 1), recorded in stereo: channel 0 is the caller, channel 1 what the caller hears. Segments from `bench/answer_wait.py` (RMS over 50 ms above 150). Wait = start of the line's next sound minus the end of the caller's sound.

```
== prod1
0 caller 10.9-12.2 18.2-18.9 27.1-30.7 37.5-39.0 49.0-51.6
0 line   0.5-8.3 13.8-15.6 21.4-24.2 32.1-34.8 40.6-46.3 53.9-56.3
1 caller 10.8-12.1 18.2-18.8 27.1-30.7 33.7-35.3 41.0-42.6 45.5-47.5 55.3-57.9
1 line   0.5-8.3 13.7-15.6 21.4-24.2 32.5-34.4 36.7-38.3 44.0-46.8 49.0-52.5 59.5-65.0
== prod2
0 caller 11.1-12.3 19.6-20.1 28.5-32.8 41.2-42.9 54.1-56.6
0 line   0.7-8.6 15.1-16.9 22.9-25.7 35.6-38.3 45.6-51.4 59.5-62.0
1 caller 30.8-32.6 40.4-40.9 53.4-56.8 60.8-62.4 64.2-65.8 70.3-72.3 73.2-75.8
1 line   26.2-27.9 35.5-37.3 47.2-50.1 59.5-61.4 68.8-70.5 78.7-85.5
== prod3
0 caller 10.9-12.2 19.2-19.9 28.0-31.6 39.2-40.8 52.0-54.6
0 line   0.5-8.4 14.8-16.7 22.5-25.4 34.4-36.6 43.6-49.3 57.5-60.0
1 caller 2.6-3.9 10.9-11.6 19.6-27.4
1 line   6.5-8.4 14.2-17.0 30.6-31.2 31.9-33.8 34.5-36.4
```

Waits in seconds:
```
prod1 0 [1.6, 2.5, 1.4, 1.6, 2.3]
prod1 1 [1.6, 2.6, 1.8, 1.4, 1.4, 1.5, 1.6]
prod2 0 [2.8, 2.8, 2.8, 2.7, 2.9]
prod2 1 [2.9, 6.3, 2.7, 3.0, 2.9]
prod3 0 [2.6, 2.6, 2.8, 2.8, 2.9]
prod3 1 [2.6, 2.6, 3.2]
```

30 answers: 29 began 1.4 to 3.2 s after the caller's last sound, one after 6.3 s (prod2, leg 1). In prod1 the waits were 1.4 to 2.6 s, in prod2 and prod3 2.6 to 3.2 s apart from that one. Recordings are kept outside the repository.
