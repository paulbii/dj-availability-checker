-- Stream Deck: wake the Streamlit availability checker and open it once it has rendered.
-- Run through ~/bin/dj-checker-button wake_checker.scpt
set py to "/Users/paulburchfield/.local/share/dj-availability-checker/venv/bin/python"
set script_path to "/Users/paulburchfield/Documents/projects/dj-availability-checker/keep_awake.py"
set log_path to "/Users/paulburchfield/Library/Logs/bigfun/checker-keepawake.log"
try
	-- tee so the button's run shows in the same log as the launchd runs; pipefail keeps the script's exit status
	do shell script "set -o pipefail; " & quoted form of py & " " & quoted form of script_path & " --open 2>&1 | tee -a " & quoted form of log_path
on error errMsg
	display dialog "Could not wake the availability checker." & return & return & errMsg with title "DJ Checker" buttons {"OK"} default button 1 with icon stop
	error number -128
end try
