@echo off
cd /d "%~dp0"
python -c "import tempfile,runpy,os; t=tempfile.TemporaryDirectory(); os.environ['EVERTHREAD_HOME']=t.name; import compare; compare.seed(); runpy.run_module('everthread',run_name='__main__')"
pause
