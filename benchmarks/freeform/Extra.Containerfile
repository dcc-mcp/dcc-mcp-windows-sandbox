FROM localhost/dcc-cua-trial:freeform2
USER root
ADD local.tar mini.tar /opt/additional/
COPY py /opt/additional/py/
COPY more.py anil ffwin freefall ffclient icode /opt/keys/
RUN chmod +x /opt/keys/anil /opt/keys/ffwin /opt/keys/freefall /opt/keys/ffclient /opt/keys/icode && \
    PYTHONPATH=/opt/additional/py:/opt/additional/src /usr/lib/openSkydive/bridge/runtime/bin/python3 -c "from skydive_agent.actions.linux_executor import _XTestFallback;from localdive.actions.input import PynputBackend;print('drivers imported')"
USER ubuntu
